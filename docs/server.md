# Server

The server is the Python package `prooflix` in `products/ingestiq/server/`. It is built with
**FastAPI** and **Pydantic v2**, runs on **uvicorn**, and is managed with
**uv**. It needs Python 3.11 or newer.

## Package structure

```mermaid
flowchart TB
    subgraph entry["Entry points"]
        main["main.py<br/>create_app()"]
        cli["cli.py<br/>serve / validate / run"]
    end

    subgraph state["Workspaces"]
        reg["workspaces.py<br/>WorkspaceRegistry"]
        rt["runtime.py<br/>build_services, switch_workspace"]
    end

    subgraph api["api/"]
        rp["pipelines.py<br/>/api/pipelines"]
        rr["runs.py<br/>/api/runs"]
        rs2["schedules.py<br/>/api/schedules"]
        rw["workspace.py<br/>/api/workspace (files)"]
        rws["workspaces.py<br/>/api/workspaces, /api/fs"]
        rsql["sql.py<br/>/api/sql, /api/catalog"]
        sch["schemas.py<br/>response models, graph"]
        deps["deps.py<br/>DI accessors"]
    end

    subgraph pipelines["pipelines/"]
        models["models.py<br/>PipelineSpec, task models"]
        wsp["workspace.py<br/>Workspace, validation"]
        tpl["templating.py<br/>${...} resolve"]
        gph["graph.py<br/>cycles, ancestors"]
        cron["cron.py<br/>Cron (5 or 6 fields)"]
        sy["schedule_yaml.py<br/>write schedule: block"]
        err["errors.py"]
    end

    subgraph engine["engine/"]
        exe["executor.py<br/>PipelineExecutor"]
        run["runners.py<br/>python / shell"]
        ctx["context.py<br/>TaskContext"]
        sched["scheduler.py<br/>Scheduler"]
    end

    subgraph runs["runs/"]
        rm["models.py<br/>Run, TaskRun, RunStatus"]
        rs["store.py<br/>RunStore"]
    end

    cfg["config.py<br/>Settings"]

    main --> cfg
    main --> reg
    main --> rt
    main --> api
    cli --> reg
    cli --> engine
    rt --> wsp
    rt --> exe
    rt --> sched
    rt --> rs
    rws --> reg
    rws --> rt
    rp --> wsp
    rp --> exe
    rp --> sy
    rs2 --> cron
    rr --> rs
    rr --> exe
    rw --> wsp
    rsql --> wsp
    sched --> cron
    sched --> exe
    exe --> wsp
    exe --> tpl
    exe --> run
    exe --> rs
    run --> ctx
    wsp --> models
    wsp --> gph
    wsp --> tpl
    models --> cron
    rs --> rm
```

| Module | Responsibility |
|---|---|
| `config.py` | `Settings` from environment variables and the values edited in the System tab (`<PROOFLIX_HOME>/parameters.json`, which win): workspaces folder, default workspace, home folder, catalog folder, scheduler on/off, max nesting depth, CORS origins, start date, linked folder defaults, client build folder |
| `main.py` | Builds the FastAPI app: makes the registry, builds the active workspace's services into `app.state`, starts/stops the scheduler with the app, serves the clients when built: the portal (`portal_dist`) at `/`, IngestIQ (`client_dist`) under `/ingestiq/`, InsightIQ (`insightiq_dist`) under `/insightiq/`, Monitoring (`monitoring_dist`) under `/monitoring/` and Settings & Management (`settings_dist`) under `/settings/`; starts and stops the Monitoring poller with the scheduler; old links to a tab (`/pipelines/...`, `/sql`, `/ingestiq/catalog`) redirect to the product that has it (`LEGACY_ROUTES`) |
| `linked_folders.py` | The source data (`source/`) and data lake (`data/`) folders per workspace (its setting, `PROOFLIX_SOURCE_DATA` / `PROOFLIX_DATA_LAKE`, or its own folder) and the links to them |
| `ingest_steps.py`, `pipelines/task_yaml.py` | Ingestion methods as steps of hand-written pipelines, and the edits of one task's lines in a YAML file |
| `workspaces.py` | `WorkspaceRegistry`: finds the workspaces in the workspaces folder, tracks added ones and the active one, saved to `<PROOFLIX_HOME>/workspaces.json` |
| `runtime.py` | `build_services()` makes `Workspace`, `RunStore`, `PipelineExecutor` and `Scheduler` for a workspace; `switch_workspace()` swaps them in `app.state`; `restart()` reads the parameters again and rebuilds everything, for **Restart server** (both refused while runs are going) |
| `cli.py` | `prooflix serve`, `prooflix validate`, `prooflix run <id> -p key=value` (tasks get the saved database connections, `ctx.connection`, as in the server) |
| `pipelines/models.py` | Pydantic models of the YAML format. Task types are a discriminated union on `type`; `schedule:` is validated with `Cron`. |
| `pipelines/workspace.py` | Lists projects and YAML files, runs per-file and whole-workspace validation, saves and deletes files (atomic writes) |
| `pipelines/parameters.py` | `ParameterSpec` (a declared parameter: type, default, required, choices, pattern), the short-form/long-form parsing, and `bind()`, which converts and checks the values of every run before it starts |
| `pipelines/templating.py` | Finds and resolves `${params...}`, `${tasks...}`, `${run...}` and `${system...}` references |
| `pipelines/graph.py` | Cycle detection, transitive dependencies, shortest path (used to report recursive calls) |
| `pipelines/cron.py` | Parses cron expressions (5 fields, or 6 with seconds first) and computes the next times in a time zone, DST-aware |
| `pipelines/details_yaml.py` | Changes a pipeline's `name` and `description` while keeping the rest of the file and its comments |
| `pipelines/schedule_yaml.py` | Adds, replaces or removes a pipeline's `schedule:` block while keeping the rest of the file and its comments |
| `engine/executor.py` | Creates runs, schedules task DAGs, runs sub-pipelines as child runs, handles retries, timeouts and cancellation |
| `engine/runners.py` | Executes `python` (import + call, printout captured) and `shell` (subprocess) tasks |
| `engine/scheduler.py` | Starts runs on their cron schedules: ticks every second, no catch-up, no overlap |
| `api/sql.py` | Catalog listing, SQL queries, import and export over the data lake with DuckDB. Delta tables (a folder with `_delta_log`, at any depth under `data/`) are always one table each, read at their current version: the schema is their parent folder and the catalog the first folder in `data/` (`data/tenant1/lakehouse/bronze/accounts` is `tenant1.bronze.accounts`, as Spark registers it in Unity Catalog). When the data lake folder points inside a catalog (`PROOFLIX_DATA_LAKE=…/tenant1/lakehouse`), the catalog is the folder above it, so the names stay the same; only folder names are read there |
| `auth.py` | Users (`PROOFLIX_HOME/users.json`, scrypt hashes), the password rules, signed session cookies, the lockout after wrong passwords, and which API paths each tab opens |
| `api/auth.py` | Sign in and out, the first admin, changing your password, and the Users tab's routes |
| `ontology.py` | InsightIQ's ontology: object types (source table in any layer, row rules, properties, links) in `ontology/<type>.yaml` (drafts in `ontology/.drafts/`), the object view each read goes through, the wizard's checks, search and links |
| `ontology_store.py` | The object model's database (PostgreSQL, `PROOFLIX_DATABASE_URL`): numbered versions of published types, actions' edits (laid over objects when read, never written to the lake) and the audit log, per workspace; tables created on first use (`sqlite:///` works for tests) |
| `search_index.py` | Fast search: an OpenSearch index per type with `index: true` (`PROOFLIX_SEARCH_URL`): full builds into a new index swapped in by alias, updates of only the objects in the files a new Delta version added or removed (`delta_log.changes_since`), a watcher that checks the indexed tables every minute (with `PROOFLIX_SCHEDULER`), one job at a time (builds check their document count), state kept in OpenSearch (`prooflix-index-state`); when it starts, the watcher removes indexes of builds cut off by a stop |
| `object_functions.py` | Functions on objects: reads `@function` settings from `functions/*.py` with `ast`, and runs published code in a separate process (`functions_runner.py`: no environment, a temporary folder, CPU, memory and 20 s limits) that reads objects only by asking the server |
| `api/functions.py` | The functions API, and the object reads a running function makes (with the caller's access; masked for AI Assist and MCP), and read functions' values as table columns |
| `object_automations.py` | Entity Guard (automations in the code): a background thread checks each enabled automation on its cron schedule (one at a time), finds the objects that entered or left its object set or changed in it, or whether a number over it crossed its line (what actions did included), and notifies channels (`alerts.py`) and/or applies an action or action function to each, as the automation's owner |
| `api/automations.py` | The automations API (`/api/ontology/automations`) |
| `function_schedule.py` | Scheduled read functions: a background thread computes each one for every object of its type on its cron schedule (and on publish or **Run now**), one run at a time, and stores the values (`prooflix_function_value`) and the run (`prooflix_function_run`) |
| `mcp_tokens.py` | Personal tokens in `PROOFLIX_HOME/mcp_tokens.json` (mode 600, SHA-256 only): create (shown once), list, revoke, check; a token acts as its user as they are now, and a deleted user's tokens are revoked. Each has a `scope`, the one door it opens: `mcp` (the MCP server; older records without a scope) or `pipelines` (the trigger API, optionally limited to some pipeline ids) |
| `api/trigger.py` | The trigger API at `/api/v1` (start pipelines with parameters, follow and cancel their runs, signed in with a `pipelines` token), and `/api/trigger-tokens` for the GUI |
| `api/mcp.py` | The MCP server at `/mcp` over the object tools (`api.ontology.object_tools`), and `/api/mcp` for the GUI |
| `object_assist.py` | AI Assist on objects: the eight tools Claude calls (list types, search, get an object, list links, run a set, aggregate, show a chart, propose an action), the system prompt and the bounded tool-use loop; the API supplies the tools, run as the user |
| `object_changes.py` | What actions did (edited values, objects created and deleted, pairs linked and unlinked), attached to each type's object view so every read sees it |
| `lineage.py`, `api/lineage.py` | The lineage graph: sources, pipelines, tables, object types and what is built on them |
| `object_sets.py` | Object sets: a type with filters, then links followed with filters of their own (at most 4 steps), compiled into one SELECT per step over the object views, with the viewer's access (no hidden types, no filters on sensitive properties they don't see) |
| `exports.py` | Background exports of a set to CSV or Parquet in `PROOFLIX_HOME/exports` (mode 600), edits laid over and masking applied, at most 5 million rows, one at a time, deleted after 24 hours |
| `link_pipelines.py` | The pipelines of computed links: one per link (`pipelines/object-link-<type>-<link>.yaml`), a Python task calling the platform task `prooflix.tasks.link_tables:build` on the link's schedule; written or removed when its type is published or unpublished |
| `api/ontology.py` | The Object Model and Objects tabs' routes, on one locked-down DuckDB per request (the SQL Editor's) |
| `alerts.py` | Alerts: message formats (`{field}` templates or regular expressions), channels (Email over SMTP, Slack, Teams, webhook) and rules in `PROOFLIX_HOME/alerts.json`, the engine that checks task log lines, cooldowns, delivery on background threads, and the history |
| `api/alerts.py` | IngestIQ's Alerts tab's routes: rules, recent alerts, the channels' list |
| `api/notifications.py` | Settings & Management's Notifications tab: the channels alerts go to |
| `kube.py` | A read-only Kubernetes API client on the standard library: in-cluster service account first (the token read on every request), then `KUBECONFIG` / `~/.kube/config` (token or client certificate; `exec` and `auth-provider` plugins are never run), and parsing of CPU and memory quantities |
| `monitoring_sources.py` | Monitoring's sources behind one interface (`read` a snapshot; Prometheus also `range`): metrics-server (metrics API for usage, core API for node capacity and pod limits) and Prometheus (PromQL over kube-state-metrics, cAdvisor and node-exporter; none, basic or bearer sign-in) |
| `monitoring_history.py` | The samples: `prooflix_monitoring_sample` in the object model's database (30 s samples for 24 hours, 5-minute averages and peaks for 7 days, older rows deleted), or the last hour in memory without one; reads average into about 240 points per series |
| `monitoring.py` | Monitoring: the sampler (every 30 s, on a thread, from the current settings' source), the limits in `PROOFLIX_HOME/monitoring.json` (mode 600, fails closed) and their checks (above for N minutes, cooldown), raising alerts through `AlertEngine.fire` |
| `api/monitoring.py` | The Monitoring product's routes |
| `connections.py` | Database connections (Oracle, SQL Server, MySQL, PostgreSQL; ClickHouse, for exports only): the fields of each type, the JDBC URL and driver, the store in `PROOFLIX_HOME/connections.json` (mode 600), and listing a database's tables and columns with pure-Python drivers (pg8000, PyMySQL, python-oracledb thin, python-tds) |
| `ingestion.py` | Ingestion jobs: a job (method, connection, tables, columns, watermarks, start date, schedule) as a generated pipeline calling its method's platform task (`query`: `prooflix.tasks.jdbc_ingest:run`; `cdc`: `prooflix.tasks.cdc_ingest:run`; `stream`: `prooflix.tasks.kafka_ingest:run`), and back (jobs calling the old `bronze.jdbc_ingest:run` still count) |
| `tasks/cdc_ingest.py` | Database CDC: a snapshot of each table over JDBC, then the change log (MySQL binlog via python-mysql-replication; PostgreSQL logical decoding, slot `prooflix_<job>` with `test_decoding`; SQL Server's own change tables, filled by SQL Server Agent's capture job and read with `cdc.fn_cdc_get_all_changes_<instance>`) merged into bronze by key. Rows carry `_change_op`, `_change_position` (commit order, as sortable text: a rerun skips what is applied), `_changed_at`, `_deleted` (deletes are flagged, not removed) |
| continuous pipelines | `continuous: true` in a pipeline's YAML (no schedule): its tasks loop until stopped, checking `ctx.stopping()` / `ctx.wait(s)` (set when the run is cancelled or the server shuts down). The scheduler starts it again (`trigger: continuous`) after a failure (waiting 30 s, doubling up to 10 minutes while it keeps failing fast) or a server shutdown or crash, never after Stop or before its first run. While one runs, the workspace can't be switched (its runs are going) |
| interrupted runs | A run that a server shutdown cancelled or a crash left going (marked failed at the next start) is started again once when the scheduler starts: same parameters, `trigger: resumed`, `resumed_from` = the ended run, shown as "resumed" in the runs list. Only if it is still its pipeline's latest root run and ended less than a day ago; Stop by hand is never resumed; continuous pipelines restart on their own (above) |
| `storage.py` | Cloud object storage: one interface (`open_store`: list the objects under a prefix, download one) over Amazon S3 and S3-compatible stores (boto3), Azure Blob / ADLS (azure-storage-blob) and Google Cloud Storage (google-cloud-storage), and `folders()`: the bucket's folders that hold files, with counts, size and most common format |
| `tasks/object_ingest.py` | Cloud storage: per folder, the files directly in it not in bronze yet (their names are kept in `_source_file`), on a table's first run only those written since the start date; copied to a temporary folder and read by Spark there (no cloud keys reach Spark), CSV and JSON as text, Parquet and Avro typed, new columns added (`mergeSchema`); CSV files with different headers are read apart; invalid JSON lines in `_rescued_value`; `_source_modified`, `_source_table`, `_ingested_at`. `reload` (Reset) reads every file again; continuous lists the folders every 10 s |
| `uploads.py` | File upload: the files uploaded in the Ingestion tab, one folder per bronze table under the workspace's data lake, `data/_uploads/<table>/` (out of git; `_` folders aren't catalog tables); plain file names with a known format only, one format per table, 1 GiB per file, 1000 files per table; written under a hidden `.part` name and renamed when complete. `object_ingest:run_uploads` loads them like a Cloud storage folder (`_source_table` `upload:<table>`, no start date), through the job `upload_<table>` (method `upload`, no connection) |
| `tasks/kafka_ingest.py` | Kafka: per partition from the offset after the highest in bronze (stored with the rows, one Delta commit per batch) to the partition's end at the start of the run; a partition with nothing yet starts at the start date. JSON values become columns (invalid ones in `_rescued_value`), text values `key` / `value`; `_kafka_*` columns |
| `db_exports.py`, `api/db_exports.py` | Database exports: gold tables, a connection, the target schema and table names, overwrite or merge by key columns, and a schedule as a generated pipeline calling `prooflix.tasks.db_export:run`, and back. A user needs the Catalog and the Ingestion tab |
| `clickhouse.py` | A small ClickHouse client over HTTP: loads Parquet files into a staging table and swaps it in with `EXCHANGE TABLES`. Used by exports only |
| `tasks/` | Platform tasks, generic Spark tasks shipped with Prooflix: `jdbc_ingest` (with `jdbc`, the JDBC helpers), `db_export` (gold tables out to a database: overwritten, or merged by key columns with an UPDATE and an INSERT in one transaction; a staging table, then the rows replaced in one transaction; a new table, or one whose columns changed, is swapped in by renaming; lists, maps and structs as JSON text) and `link_tables`. Only `PLATFORM_TASKS` can be called; they use the workspace's Spark runtime (`workspace_runtime()`: `runtime.spark_session`, `runtime.catalog`, `infra.materialization`). The executor puts the project's `src/` first before calling one, and runs the old workspace entrypoints `bronze.jdbc_ingest:run` and `gold.link_tables:build` as the platform tasks unless the workspace has its own copy |
| `api/ingestion.py` | The Ingestion tab: connections (save, test, list tables) and jobs |
| `flows.py` | Ingestion flows: a flow (parameters, schedule, ordered steps: `ingest`, `code`, `pipeline`) as a generated pipeline whose first line marks it a flow, and back; the step catalog's reader of a project's `src/` (public top-level functions, their arguments and type hints, read with `ast`, never imported) and the output keys of each function's newest successful run. See [ingestion-flows-design.md](ingestion-flows-design.md) |
| `api/flows.py` | The Ingestion tab's flows and step catalog (`/api/ingestion/flows`, `/api/ingestion/step-catalog`) |
| `delta_log.py` | Replays a Delta table's `_delta_log` (newest checkpoint, then later commits) to list the Parquet files of its current version, so overwritten rows aren't read twice. Refuses deletion vectors and column mapping. |
| `api/workspace.py` | The active workspace's files: tree, file content, import of uploaded folders, removal to trash |
| `api/workspaces.py` | Create, list, activate and forget workspaces; list server folders for the folder picker |
| `api/system.py` | The system parameters: list them with their value, default and source, save an edited value (checked first), and restart in place |
| `runs/models.py` | `Run`, `TaskRun`, `RunStatus` |
| `runs/store.py` | Thread-safe in-memory run index mirrored to `<workspace>/.prooflix/runs/<id>.json` |

## Data model

```mermaid
erDiagram
    PIPELINE_FILE ||--|| PIPELINE_SPEC : "parsed into"
    PIPELINE_SPEC ||--|{ TASK : contains
    TASK }o--o| PIPELINE_SPEC : "pipeline task calls"
    PIPELINE_SPEC ||--o{ RUN : "executed as"
    RUN ||--|{ TASK_RUN : has
    TASK_RUN |o--o| RUN : "child_run_id"
    RUN }o--o| RUN : "parent_run_id / root_run_id"

    RUN {
        string id
        string pipeline
        RunStatus status
        json parameters
        json outputs
        string error
        string parent_run_id
        string parent_task_key
        string root_run_id
        int depth
        string trigger
        datetime scheduled_for
    }
    TASK_RUN {
        string key
        string type
        RunStatus status
        int attempt
        int max_attempts
        json output
        string error
        list logs
        string child_run_id
    }
```

* A top-level run has `parent_run_id = null` and `root_run_id = id`.
* A child run created by task `ingest` of run `R` has
  `parent_run_id = R`, `parent_task_key = "ingest"`, the same `root_run_id`
  as `R`, and `depth = R.depth + 1`. The parent task's `child_run_id` points
  to it.
* `GET /api/runs/{id}/tree` follows these links to return the whole hierarchy.
* `trigger` says what started a run: `manual` (the UI, API or CLI), `schedule`
  (then `scheduled_for` holds the cron time it was due) or `pipeline` (a child
  run started by a parent's task).
* `TaskRun.logs` holds the task's log lines, including everything a Python task
  printed; the client shows them as the task's printout.

## Execution engine

```mermaid
flowchart TD
    A["start(pipeline_id, params)"] --> B["prepare()<br/>load_all + validate<br/>check params<br/>create Run PENDING"]
    B -->|invalid| X["PipelineValidationError → HTTP 422"]
    B --> C["asyncio.create_task(_execute)"]
    C --> D{"tasks left?"}
    D -->|yes| E["mark tasks with a failed/skipped<br/>upstream as SKIPPED"]
    E --> F["start every task whose<br/>dependencies all SUCCEEDED"]
    F --> G["await FIRST_COMPLETED"]
    G --> D
    D -->|no| H{"all tasks SUCCEEDED?"}
    H -->|yes| I["resolve outputs<br/>Run SUCCEEDED"]
    H -->|no| J["Run FAILED<br/>error = first failed task"]

    F -.-> T["_run_task (per attempt)"]
    T --> T1{"type"}
    T1 -->|python| P["load_callable → to_thread / await"]
    T1 -->|shell| S["create_subprocess_shell<br/>stream lines to logs"]
    T1 -->|pipeline| SP["prepare child run<br/>(depth + 1)<br/>launch + await child task"]
    SP -->|child SUCCEEDED| O["task output = child outputs"]
    SP -->|child failed/cancelled| FL["SubPipelineFailed"]
```

### Concurrency

* All runs execute on the server's single asyncio event loop. Shell tasks are
  subprocesses; synchronous Python tasks run in the default thread pool;
  `async` Python tasks run on the loop.
* Each run, including each child run, is its own `asyncio.Task`, registered in
  `PipelineExecutor._active` so it can be cancelled by id.
* Run records are only mutated on the event loop. Log lines written from worker
  threads are handed to the loop with `call_soon_threadsafe`. API handlers are
  `async` so they read records on the same thread.

### Retries, timeouts, cancellation

| Situation | Behaviour |
|---|---|
| Task raises, retries left | Error is logged, `attempt` increases, task runs again |
| `timeout_seconds` exceeded | The attempt fails with "Timed out after Ns". A timed-out *thread* cannot be killed and finishes in the background; shell processes are killed. |
| Cancel a top-level run (**Stop** in the client) | Its asyncio task is cancelled. Running tasks and child runs become `CANCELLED`, and shell processes are killed. A Python task's thread cannot be killed: its code runs on to the end in the background (and can still write files). |
| Cancel a child run only | The child becomes `CANCELLED`. The parent task fails with "was cancelled" and its downstream tasks are skipped. |
| Server restarts mid-run | On startup `RunStore.recover_interrupted()` marks leftover `RUNNING`/`PENDING` runs as `FAILED`. |

### Distributed runs

With `PROOFLIX_COMPUTE=kubernetes`, a run's Python tasks execute in a **worker**: a Kubernetes Job with the run's own Spark
application, which asks for executors on other machines. Sub-pipelines use the root run's worker. Shell tasks and the Rebuild fast
search step stay on the server, and a run with nothing else never starts a worker.

| Module | What it does |
|---|---|
| `compute.py` | Profiles, the worker's Job, the executors' pod template and the Spark settings |
| `kube_jobs.py` | Creates, watches and deletes the Jobs |
| `run_workers.py` | The server's side: which worker a run has, its calls, and what happens when a worker is lost |
| `api/worker.py` | `/api/worker/*`: what a worker asks the server, with its run's token |
| `worker.py` | `prooflix worker`, the program in the pod |
| `code_package.py` | The project's `src/`, `conf/` and `seeds/`, packed once per run |
| `storage_check.py` | `prooflix storage-check` |

* **Code** is packed when the run's first task needs the worker, and stays that version for the whole run. In the worker, `data/` and
  `source/` are links to the shared volumes, so task code doesn't change. Spark gives the executors the same files at the same
  path (`/work/code`), so a job may read `seeds/x.csv` on them too.
* **Profile:** `compute:` in the pipeline ([pipelines.md](pipelines.md#compute-profiles)). A run with no profile of its own takes the
  largest that its sub-pipelines name, otherwise the default.
* **Limit:** a run over `PROOFLIX_MAX_WORKERS` waits, and its log says so. Waiting doesn't count towards `timeout_seconds`.
* **Stop and timeout:** the task sees `ctx.stopping()` and its Spark jobs are cancelled. After 30 seconds its worker is deleted.
  Unlike in local mode, a timed-out attempt has always ended before the next one starts.
* **Lost worker:** no heartbeat for 60 seconds, or its pod ended. The Job is deleted, and the task starts again in a new worker **only
  once the old pod is gone**, so two attempts never write at the same time. This happens once per task, on top of its `retries`, and not when the
  worker ran out of memory. The end of the dead worker's own output is added to the task's log.
* **Server restart:** the run is marked `FAILED`, as in local mode. Its worker leaves by itself, and the new server removes any that are left before it starts another.
* **Tokens:** the token in the Job works once, to register. The worker then gets another that only it knows, which dies with it. Connections are
  given only when a task's parameters or the pipeline's `connections:` name them.

## Scheduler

`engine/scheduler.py` runs inside the server and is started and stopped with
the app (and rebuilt when the active workspace changes). Every second it
reloads the pipelines and, for each valid pipeline with an enabled
`schedule:`, starts a run when the cron's next time after the last check has
passed.

```mermaid
flowchart TD
    T["tick (every second)"] --> L["load_all()"]
    L --> P{"pipeline has an<br/>enabled schedule?"}
    P -->|no| N["forget / skip"]
    P -->|"new or changed"| S["start counting from now<br/>(no catch-up)"]
    P -->|yes| D{"next cron time after<br/>the last check ≤ now?"}
    D -->|no| W["wait for the next tick"]
    D -->|yes| R{"a run of it still going?"}
    R -->|yes| K["record skipped_at"]
    R -->|no| X["executor.start(trigger=schedule,<br/>scheduled_for=due)"]
```

* **No catch-up**: times missed while the server was down, or before a schedule
  was added or changed, are not run afterwards; only the latest due time runs.
* **No overlap**: a due run is skipped (and recorded as skipped) if the
  previous run of the pipeline is still going.
* Cron expressions have 5 fields (`minute hour day-of-month month
  day-of-week`) or 6 with seconds first (`*/15 * * * * *` is every 15 seconds),
  and are matched in the schedule's time zone.
* Scheduler state (last run, last skip, last error) is in memory and shown in
  each pipeline's `schedule` info; `PROOFLIX_SCHEDULER=0` turns it off.

## REST API

Interactive docs are at `http://127.0.0.1:8000/docs` while the server runs.

**Pipelines and runs**

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/health` | | `{status, version, workspace}` (the active workspace) |
| GET | `/api/pipelines` | | `PipelineSummary[]` (invalid ones included, with `errors`; `project`, `file` and `schedule` info; `parameters`: the defaults, `parameter_specs`: each parameter's declaration) |
| GET | `/api/pipelines/{id}` | | `PipelineDetail`: summary + `source`, `spec`, `graph{nodes,edges}`, `used_by` |
| POST | `/api/pipelines/{id}/validate` | `{source}` | `{valid, errors}`. Validates unsaved YAML against the rest of the workspace. |
| PUT | `/api/pipelines/{id}[?create_only=true]` | `{source}` | `201`/`200 PipelineDetail`, `422 {detail:{errors}}`, `409` if `create_only` and it exists |
| DELETE | `/api/pipelines/{id}` | | `204`, or `409` when other pipelines call it; admins only (`403`) |
| PUT | `/api/pipelines/{id}/details` | `{name, description}` | `PipelineDetail`; changes only those lines of the YAML, the id stays. `409` for a file another screen makes |
| PUT | `/api/pipelines/{id}/schedule` | `{cron, timezone, enabled}` | `PipelineDetail`; writes the `schedule:` block into the YAML. `422` for an invalid cron or time zone. |
| DELETE | `/api/pipelines/{id}/schedule` | | `PipelineDetail` without a schedule (runs only when started) |
| GET | `/api/pipelines/{id}/tasks/{key}/code` | | `{type, language, path, content, line}`: the Python module (at the function), shell command or sub-pipeline YAML a task runs |
| GET | `/api/pipelines/{id}/ingest-steps` | | `{steps, refused, generated, pipeline_steps, folder_readers}`: its steps that are ingestion methods, as a flow's Ingest steps, and why they can't be changed here (`null`: they can) |
| POST | `/api/pipelines/{id}/ingest-steps` | `{step, before}` | `201 PipelineDetail`. Adds an ingestion step (`after`: the steps it waits for; `before`: the steps that wait for it), changing only its lines in the YAML. Needs the Ingestion tab too (`403`); `409` for a table already ingested or a file another screen makes, `422` for a bad step |
| PUT | `/api/pipelines/{id}/ingest-steps/{key}` | `{step, before}` | `PipelineDetail`. Changes a step, method and name included (a new name is followed everywhere) |
| POST, PUT | `/api/pipelines/{id}/pipeline-steps`, `/api/pipelines/{id}/pipeline-steps/{key}` | `{step: {kind: "pipeline", key, pipeline, parameters, after, ...}, before}` | `PipelineDetail`. Adds or changes a step that runs another pipeline, checked as when the YAML is saved (`422`: unknown pipeline or parameter, a pipeline that runs itself). `409` for one that loads the shared folder (an ingestion step) |
| DELETE | `/api/pipelines/{id}/tasks/{key}` | | `PipelineDetail`. Removes any step, for admins only (`403`); the steps that waited for it wait for what it waited for. `422` when its output is used elsewhere, deleting the only step leaves `tasks: []`, a pipeline that can't run until it has a step (`409` when another pipeline runs it, `422` when it has an active schedule); `409` for a file another screen makes; an ingestion step needs the Ingestion tab too |
| POST | `/api/pipelines/{id}/runs` | `{parameters}` | `202 Run` (its `parameters` are the values used, defaults included), `404`, `422 {detail:{errors}}` (invalid pipeline, unknown parameters, or values that don't match their declaration: every problem listed) |
| POST | `/api/schedules/preview` | `{cron, timezone}` | `{valid, cron, next_runs[5], error}`: checks a cron without saving |
| GET | `/api/runs?pipeline=&root_only=true&limit=50` | | `Run[]`, newest first |
| GET | `/api/runs/{id}` | | `Run` |
| GET | `/api/runs/{id}/tree` | | `Run` + `children: RunTree[]` (recursive) |
| POST | `/api/runs/{id}/cancel` | | `Run`, or `409` if already finished |

**Workspace files** (in the active workspace)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/workspace/tree` | | The folder tree (hidden folders like `.prooflix` left out) |
| GET | `/api/workspace/file?path=` | | `{path, size, content, modified}` (first 1 MB; `binary: true` for binary files) |
| PUT | `/api/workspace/file` | `{path, content, modified}` | Saves an existing text file (up to 1 MB) and returns it. `409` when the file changed since it was opened (`modified`), `404` for hidden or missing files, `413` too large, `422` binary; never reaches `PROOFLIX_HOME` |
| POST | `/api/workspace/import` | `{files: [{path, content_base64}], overwrite}` | `{written, pipelines}`; `409` with `conflicts` when files exist and `overwrite` is false |
| DELETE | `/api/workspace/item?path=` | | Moves a file or folder to `.prooflix/trash/<time>/` |
| GET | `/api/workspace/folders/{source-data,data-lake}` | | `{kind, link, path, origin, workspace_setting, server_default, linked, reset, start_date, problem}`: the folder `source/` or `data/` uses and whether it is the workspace's choice, the server default or its own folder (`reset`: chosen over the server default). `start_date` (source data): the system start date in use |
| PUT | `/api/workspace/folders/{source-data,data-lake}` | `{path, reset}` | Sets the active workspace's folder (`null`: back to the default; `reset: true`: the workspace's own folder even over the server default, saved as `null` in its settings, no files touched); `source/` or `data/` becomes a link to it. `400` if it doesn't exist, is inside the workspace, or the workspace's own folder holds files |

**Workspaces**

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/workspaces` | | `{active, root, workspaces: [{name, path, active, default, in_root, exists, branch, is_copy}]}` (`branch`: the git branch checked out there; `is_copy`: a copy in `PROOFLIX_HOME/workspaces`); `active` is `null` while the list is empty |
| POST | `/api/workspaces` | `{parent, name}` | `201` entry. Creates `<parent>/<name>/` with `pipelines/` and `src/`; does not make it active unless the list was empty. `409` if it exists. |
| POST | `/api/workspaces/import` | `{name, files: [{path, content_base64}], activate}` | `201` `{workspace, written, pipelines}`. Creates `PROOFLIX_HOME/workspaces/<name>/` from the uploaded files (adding `pipelines/` and `src/` if missing) and makes it active unless `activate` is false. `409` if the folder exists. |
| POST | `/api/workspaces/find` | `{name, files}` | `[{path, matches, branch}]`: where a folder chosen in the browser is on the server (the browser never gives the path), to work on it in place. Searches breadth-first around the workspaces folder, the usual code folders and then the home folder, skipping hidden and data folders, for folders of that name with `pipelines/`; ranked by how many of the given files they hold, stopping at one that holds them all (4 seconds at most) |
| POST | `/api/workspaces/import-path` | `{path, mode, name, activate}` | `201` `{workspace, mode, source, copied_files, pipelines}`. Imports a project on the server from its exact path (it needs `pipelines/`): `mode: "in_place"` works on the folder where it is (in a git checkout, the branch checked out there), `"copy"` copies it into `PROOFLIX_HOME/workspaces/<name>` without `.git`, caches and virtualenvs (links such as `data/` stay links). `409` when the copy exists; `400` for a folder in, holding or above the server's private files |
| PUT | `/api/workspaces/active` | `{path}` | The list, with `path` active. `409` while runs are going. |
| DELETE | `/api/workspaces?path=` | | The list without `path`. Its folder is never touched; one in the workspaces folder is remembered as hidden. Removing the active workspace switches to another first (none if it was the last; `409` while runs are going). `400` for `PROOFLIX_WORKSPACE`. |
| GET | `/api/fs/dirs?path=` | | `{path, parent, dirs}`: sub-folders on the server, for the folder picker. Default: the workspaces folder. |

**Object Model** (InsightIQ's ontology; `/api/ontology` belongs to the `ontology` tab (shown as Object Model), `/api/ontology/objects` to `objects` or `ontology`; definitions are `ontology/<type>.yaml` in the active workspace, drafts `ontology/.drafts/<type>.yaml`)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/ontology/sources` | | `[{table, layer, delta, rows, columns: [{name, type}]}]`: the catalog's tables in any layer (hidden schemas left out) |
| GET | `/api/ontology/types` | | `{types, drafts, broken}`: published types, drafts, and files that can't be read |
| GET, DELETE | `/api/ontology/types/{name}` | | `{type, modified, path}`; DELETE unpublishes (removes the file) |
| GET, PUT, DELETE | `/api/ontology/drafts/{name}` | PUT `{type, modified}` | `{type, modified}`. PUT is validated (`422` with the reasons, and when the name differs from the path); `409` when the draft changed since `modified` |
| POST | `/api/ontology/check` | `{type, steps?}` | `{ok, checks: [{step, name, status, severity, detail}], stats: {before, after, links}}`: the wizard's checks against the data (`status` ok, fail or info; `severity` block or warn) |
| POST | `/api/ontology/metrics/run` | `{type, metric}` | `{metric, value, shown, seconds}`: one metric's value over every object of the (draft) type now, as it is being edited (the wizard's **Run**); `404` no such metric, `422` it can't be measured |
| POST | `/api/ontology/preview` | `{type, limit}` | `{sql, objects}`: sample objects through the draft's object view, masked for the user |
| POST | `/api/ontology/publish` | `{type, modified}` | Runs every check on the whole table; `422` with the blocking ones, `409` when the published type changed since `modified` (or exists and `modified` is null); else writes the file, drops the draft and answers `{type, modified, path, checks}` |
| GET | `/api/ontology/objects/types` | | The published types, each with `all_links` (its own and the reverse ones) |
| GET | `/api/ontology/objects/search?q=&type=&limit=&offset=` | | `{groups: [{type, objects, more, error, engine, note, total}]}`: objects whose key or searchable (not sensitive) properties contain `q`; `total` is how many match over every page (the index's `_count` or a lake `count(*)`, only when one page doesn't hold them all; null if it can't be counted) |
| GET | `/api/ontology/objects/{type}/{pk}` | | `{object, layer, table, links: [{name, target, count, ...}]}` |
| GET | `/api/ontology/objects/{type}/{pk}/links/{link}?limit=` | | `{link, layer, objects, more}` |
| POST | `/api/ontology/objects/{type}/{pk}/actions/{action}` | `{values, reason}` | Applies an action: checks the user may run it, the reason, required values, choices and types; records the edits and an audit entry; answers `{object}` with the edit laid over (null after a delete). A link or unlink action takes `values: {to: key}`. `422` for one that creates, `403` not allowed, `409` without the database |
| GET | `/api/ontology/objects/{type}/{pk}/history` | | `{available, error, runs: [{run, action, reason, by, at, values, event, links}]}`: the actions applied to the object, newest first; `event` is created, deleted, restored or null, `links` `[{link, to, linked}]` |
| POST | `/api/ontology/objects/{type}/create` | `{action, values, reason}` | Makes an object with one of the type's create actions: `201 {object}`. `409` when its key is in use or was deleted |
| POST | `/api/ontology/objects/{type}/{pk}/restore` | `{reason}` | Brings back an object an action deleted (whoever may run a delete action of the type). Until then `GET` on it answers `410` saying who deleted it and when |
| GET | `/api/ontology/lineage` | | `{nodes: [{id, kind (source, pipeline, table, type, function, guard, set, app), key, label, …}], edges: [{from, to, how (declared, known, inferred)}], hidden}`: the workspace's lineage, with what the user may see; `hidden` counts the rest |
| GET | `/api/ontology/objects/status` | | `{database: {configured, ok, kind, error}, admin}` |
| GET | `/api/ontology/principals` | | The roles and users access rules can name: `[{principal, label, role}]` |
| GET | `/api/ontology/types/{name}/versions` | | `[{version, by, at}]` (needs the database) |
| GET | `/api/ontology/index` | | `{configured, ok, error, types: {name: {enabled, ready, stale, state: {docs, built, updated, fingerprint}, job}}}`: each type's fast-search index and its current job (`job.state` queued, running, done, failed, cancelled; `done`/`total` for progress) |
| POST | `/api/ontology/index/{name}/rebuild[?full=true]` | | The job: by default applies the table's new Delta versions (from scratch where there is no index yet, the definition changed or the changes can't be followed); `full=true` rebuilds from the whole table (a new index, swapped in when complete); `409` when Fast search is off or OpenSearch isn't set |
| POST | `/api/ontology/index/{name}/cancel` | | `{cancelled}`: stops the running job (a half-built index is deleted; the watcher doesn't restart it until Rebuild or a publish) |
| POST | `/api/ontology/index/rebuild[?full=true]` | | `{queued, full}`: brings the index of every type with Fast search on up to date, one after another: by default only its table's new Delta versions (a type is built from scratch where it has no index yet, its definition changed or the changes can't be followed); `full=true`: every index from scratch |
| POST | `/api/ontology/sets/run` | `{set, limit, offset}` | `{steps: [{type, link, count}], objects, more, sql}`: each step's count and a page of the last step's objects; `422` for a type, link or property the viewer can't use, `409` when a link table isn't built yet |
| GET, POST | `/api/ontology/sets` | POST `{name, description, shared, set}` | The user's own sets and the shared ones (`{available, sets}`); POST saves a new one (needs the database) |
| PUT, DELETE | `/api/ontology/sets/{id}` | PUT as POST | Only its owner or an admin; a private set of someone else answers `404` |
| GET | `/api/ontology/apps/types` | | The published types the user sees, as `/api/ontology/objects/types` (for an app's builder and viewer) |
| POST | `/api/ontology/apps/run` | `{set, limit, offset, sort, desc}` | A table widget's page: `{type, objects, more, total}` for the set's last step (the app's filters are in the set), sorted by a property (not a sensitive one) or by title; `422`/`409` as `/sets/run` |
| POST | `/api/ontology/apps/aggregate` | `{set, measure, metric, property, group_by, bucket, order, limit}` | A number's or a chart's values: `{type, metric, property, measure, unit, shown, groups_total, rows: [{group, value}]}`; `measure` is one of the last step's type's metrics (in place of `metric` and `property`; `shown`: its label, format and decimals; `422` when it has no such metric) over the set's last step, one row (`All`) without `group_by`; `group_by` is a property of that type or `Type.property` of an earlier step's; `422` for a sensitive property |
| POST | `/api/ontology/apps/values` | `{type, property}` | A list filter's choices: `{values: [{value, count}], more}`, the 50 most common values the user sees; `422` for a sensitive property |
| GET, POST | `/api/ontology/apps` | POST `{name, description, shared, app}` | The user's own apps and the shared ones (`{available, apps}`); POST saves a new one (needs the database; `app` is `{widgets: [...]}`: `table`, `filter` and `text` widgets with their `layout` on a 12-column grid, checked by `object_apps.AppDef`) |
| POST | `/api/ontology/apps/object`, `.../linked`, `.../history` | `{type, key}`, linked also `{link}` | A table's selected object, as `GET /api/ontology/objects/{type}/{pk}` and its `links` and `history` |
| POST | `/api/ontology/apps/action`, `.../restore` | `{type, key, action, values, reason}` (`key` null for one that creates); restore `{type, key, reason}` | A table's button: the same checks as on the object's page |
| GET, POST | `/api/ontology/apps/functions?type=`, `/api/ontology/apps/function` | POST `{type, key, name, params, reason, apply}` | The type's functions, and an action function's preview or run from a table's button |
| GET, PUT, DELETE | `/api/ontology/apps/{id}` | PUT as POST | One app; only its owner or an admin changes or deletes it, a private app of someone else answers `404`; saves and deletes are audited (`app_saved`, `app_deleted`) |
| POST | `/api/ontology/objects/assist` | `{question, turns: [{question, answer}]}` | `{answer, proposals: [{id, type, key, title, action, label, values, reason}], charts: [{id, kind, title, labels, series: [{name, values}], unit, metric, property, type, group_by, split_by, more, query}], sources: [{id, kind, set, type, count \| measure, metric, property, group_by, bucket, split_by, label}], tool_calls, model}`; `sources` are the queries the answer cites as `[Q1]` (an object set, and what an aggregate measured), `query` a chart's: AI Assist answers a question about objects with tools over the Object API, as the user, only on types with `ai: true`, sensitive values always masked; actions are only proposed (applied with the actions route). Each question and tool call is audited (`ai_question`, `ai_tool`). The panel's Stop aborts the request: the server notices the browser has gone before its next request to Claude or tool call, ends the question (`499`) and audits `ai_stopped`. `409` with no type open to AI Assist or AI Assist off |
| GET | `/api/ontology/functions` | | `{available, admin, folder, modules: [{module, path, state, problems, functions, published}]}`: the workspace's `functions/*.py`, read from source (never run to list them); `state` new, published, changed (the file differs from what runs) or removed; `schedules`: each published scheduled function's `{schedule, running, next, last: {started, finished, state, objects, errors, detail, by}}` |
| GET | `/api/ontology/functions/{module}` | | `{code, sha, published_code}` |
| PUT | `/api/ontology/functions/{module}` | `{code, base}` | Save the module's file (admins only): `base` null creates it (`409` if it exists), else the `sha` of the code that was edited (`409` when the file changed since). Saving runs nothing; returns `{sha, problems, functions}`; audited `function_saved` |
| DELETE | `/api/ontology/functions/{module}?base=&unpublish=` | | Delete the file (admins only) if it is still that code (`409` otherwise). A published module: `409` unless `unpublish=true`, which unpublishes it first (as `DELETE …/publish`); audited `function_deleted` |
| GET | `/api/ontology/functions-template?type=` | | `{code}`: a starter module with one read function on the type |
| POST | `/api/ontology/functions/{module}/test` | `{function, key, params}` | Runs the file as it is on one object (admins only): `{kind, value or error, edits, output}`; never applies edits |
| POST, DELETE | `/api/ontology/functions/{module}/publish` | | Publish the file as it is (a new version in the database) / stop running it. Admins only; `422` for a module with problems, `409` for a function name another module publishes |
| GET | `/api/ontology/objects/functions?type=` | | The published functions on types the user sees, with `can_run` for action functions |
| GET | `/api/ontology/automations` | | `{available, admin, channels: [{id, name, kind}], automations: [{id, name, description, owner, enabled, automation, last, next, running}]}`: the user's automations (an admin's: all) |
| GET | `/api/ontology/automations/{id}` | | One automation with `run_count` (how many checks it has had) and `runs`, its last 20 checks: `{started, finished, state (running, baseline, done, partial, failed, reset), members, entered, acted, errors, detail, objects, digest}`; `digest` (an insight digest's check): `{at, type, members, segment_by, values: {metric: {label, total, shown, segments}}, findings: [{measure, label, kind (up, down, new, gone, outlier), segment, before, now, score, text, set}], headline, summary, previous, sent}` |
| POST, PUT | `/api/ontology/automations`, `/api/ontology/automations/{id}` | `{name, description, enabled, automation: {trigger: {kind: "enters_set" \| "leaves_set" \| "changes" \| "threshold" \| "digest", set, schedule, watch: [property], threshold: {measure ("" is the count), op (gt, gte, lt, lte), value} \| null, digest: {measures, segment_by, threshold, always, ai_summary} \| null}, notify: {channels, severity, message} \| null, action: {kind: "action" \| "function", name, values, reason} \| null}}` | Create (owned by the user) or change (owner or admin) one, checked with the user's access (the set, the action and whether they may run it, the channels). A changed set, watched property or threshold starts again from how things are now (a digest: a changed set, metrics or segment, from today's values). A digest needs `notify` and no `action`; its metrics and segment are checked (`422`). Audited `automation_saved` |
| GET | `/api/ontology/automations/{id}/runs` | `?offset=0&limit=25` (1–100) | Its checks a page at a time, newest first (as in `runs` above), and how many there are: `{runs, total}` (owner or admin) |
| DELETE | `/api/ontology/automations/{id}` | | Delete it and its checks; audited `automation_deleted` |
| POST | `/api/ontology/automations/{id}/runs/delete` | `{ids: [...]}` (up to 500) or `{all: true}` | Delete some or all of its checks (owner or admin), never one still running: `{deleted}`. With no finished check left, its next check starts again (a baseline; a digest, a first digest). Audited `automation_checks_deleted` |
| POST | `/api/ontology/automations/{id}/check` | | Check it now (queued): `{queued}` |
| POST | `/api/ontology/functions/{name}/run` | | Compute a scheduled function for every object now (admins only): `{queued}` (false when it's already queued or running); audited `function_run` |
| GET | `/api/ontology/objects/column-functions?type=`, `/api/ontology/apps/column-functions?type=` | | The read functions on the type that can be a column (number, string or boolean), with `schedule` |
| POST | `/api/ontology/objects/function-values`, `/api/ontology/apps/function-values` | `{type, keys (≤100), functions (≤8)}` | `{values: {key: {function: value}}, errors: {function: message}, stored: [function]}`: scheduled functions' stored values; the others run now with the user's access, one process per module |
| POST | `/api/ontology/objects/{type}/{pk}/functions` | | `{values: {name: {value, ms} or {error}}}`: the type's published read functions on this object, run with the user's access |
| POST | `/api/ontology/objects/{type}/{pk}/functions/{name}` | `{params, reason, apply}` | An action function: `apply: false` returns the edits it would make, `apply: true` runs it again and applies them (each object's edits recorded as action `fn:<name>`, audited `function_action`). Edits must be to types the user sees, real properties (not the key, not sensitive ones the user can't see), values of the property's type, objects that exist; `403` when the function's `allowed` doesn't include the user |
| GET | `/api/ontology/objects/proposals` | | `{available, error, proposals}`: the actions AI apps proposed to the user over MCP in the last 7 days (`state` pending, applied or dismissed), newest first |
| POST | `/api/ontology/objects/proposals/{id}/apply`, `.../dismiss` | | Apply runs the action as the user, checked again (once: `409` after that); dismiss drops it. Only the proposal's user (`404` otherwise) |
| POST | `/mcp` | JSON-RPC 2.0 | The MCP server over the Object API (Streamable HTTP, stateless, JSON replies): `initialize`, `ping`, `tools/list`, `tools/call` with the object tools (all of AI Assist's but `show_chart`), as the user of the personal token in `Authorization: Bearer pfx_...`. Only types open to AI Assist, sensitive values masked, objects with their `url`; `propose_action` keeps a proposal. Audited (`mcp_connect`, `mcp_tool`), 120 calls a minute per token. `404` while `PROOFLIX_MCP` is off, `401` without a valid token, `403` for a user without the Objects tab or a browser origin that isn't local or Prooflix's; GET and DELETE answer `405` |
| GET | `/api/mcp/status` | | `{enabled, users, url, admin, days}` for the Connect an AI app page |
| GET, POST | `/api/mcp/tokens` | POST `{name, days}` (7, 30, 90 or 365) | The user's personal tokens (`?everyone=true`: everyone's, admins); POST creates one and returns it once (`token`), then only its last four characters (`hint`). `409` while MCP is off or users are off; at most 10 per user |
| DELETE | `/api/mcp/tokens/{id}` | | Revokes the user's own token (an admin: anyone's) |
| POST | `/api/ontology/exports` | `{set, format, name}` | Starts an export of the set's last step (`csv` or `parquet`): `{id, state, rows, total, ...}` |
| GET | `/api/ontology/exports` | | The user's exports (all for admins), newest first; older than 24 hours are deleted |
| GET, DELETE | `/api/ontology/exports/{id}/file`, `/api/ontology/exports/{id}` | | Download (its owner or an admin) / delete |
| GET | `/api/ontology/objects/suggest?q=&limit=` | | Autocomplete from the indexed types the user sees: `[{type, pk, title}]` |
| GET | `/api/ontology/audit?event=&type=&user=&limit=` | | The audit log, newest first: `[{id, at, user, event, type, pk, detail}]`; events `publish`, `unpublish`, `action`, `read_sensitive`, `view_as`. Admins only while users are on |

Each type's `access` (`view`, `sensitive`: `role:admin`, `role:user`, `user:<name>`) says who sees it
(empty: everyone with the Objects tab) and its sensitive properties (besides admins); a type the user
may not see is left out everywhere (types, search, links) and answers `404`. Each action's `allowed`
says who may run it (empty: admins only). Links are stored as a property on each side, as a link table your pipelines build (`storage: table`, `table`, `from_column`, `to_column`; many-to-many allowed) or computed (`storage: computed`, `sql`, `schedule`): publishing writes its pipeline, which builds `<catalog>.gold.link_<type>_<link>` with Spark; publishing a new or changed computed link needs an admin while users are on (its SQL runs on Spark, principle 14). `/api/ontology/sets` and `/api/ontology/exports` belong to the `objects` or `ontology` tab; `/api/ontology/apps` to the `apps` tab only, so a user with just the Apps tab can use apps (every widget still runs with their own access, row rules and masking). Search uses a type's index when it is built for its current definition (each group says `engine`: `index` or `lake`, with a `note` when the index couldn't be reached and the lake was searched); the index holds no sensitive properties, and results get access, masking and edits as any read. `/api/ontology/preview` takes `as_user` (*View as user*:
never more than the caller sees). Publishing records a version (`version` in the answer) when the
database is set.

Objects are `{type, pk, title, properties}`. Sensitive properties are `••••` for everyone but admins
while users are on. Row filters are one expression on the table's own columns (no `;`, comments,
`SELECT`, `FROM` or table functions); every query is one read-only SELECT on the SQL Editor's
locked-down DuckDB, stopped after 30 seconds.

**Alerts** (the Alerts tab; admins and users given the `alerts` tab)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/alerts/kinds` | | Channel types (`email`, `slack`, `teams`, `webhook`) with their fields, and the severities |
| GET | `/api/alerts/channels` | | `[{id, kind, name, config}]` for choosing a rule's channels; secrets are `********`. Channels are changed under `/api/notifications` |
| GET | `/api/notifications/kinds` | | Channel types with their fields (an email channel: SMTP server, port, security, user, password, From, To) |
| GET | `/api/notifications/channels` | | `[{id, kind, name, config, used_by}]`: secrets (`url`, `password`, `authorization`) `********`; `used_by` names the alert rules and Monitoring limits that send to it |
| PUT | `/api/notifications/channels/{id}` | `{kind, name, config, copy_from}` | The channel; `********` keeps a saved secret, or with `copy_from` (Duplicate) the source channel's. Slack URLs must be `https://hooks.slack.com/…`, Teams `https://…`; `422` for a `copy_from` id that exists already |
| DELETE | `/api/notifications/channels/{id}` | | `204`; `409` while a rule or a Monitoring limit sends to it |
| POST | `/api/notifications/channels/{id}/test` | | `{ok, error}` after sending a test alert (errors never show a secret) |
| GET / POST | `/api/alerts/rules` | `{name, enabled, mode, pattern, severity, pipelines, channels, cooldown_seconds}` | Rules; `mode` is `format` (text with `{fields}`) or `regex`; empty `pipelines` / `channels` mean all |
| PUT / DELETE | `/api/alerts/rules/{id}` | as above | The rule / `204` |
| POST | `/api/alerts/try` | `{mode, pattern, line}` | `{matches, fields}` (nothing is sent) |
| GET | `/api/alerts/history` | | The last 200 alerts, newest first, with each channel's delivery `status` (`sending`, `sent`, `failed`) and error |
| POST | `/api/alerts/history/delete` | `{ids}` | `{deleted}`: removes those alerts from the history (`ids: null` removes all) |

Every task log line is checked against the enabled rules as it is written (`TaskRun.log` → `AlertEngine.handle`), except the `$ command` line shell tasks echo. Deliveries run on background threads with a 10 second timeout, so they never slow a run. `alerts.json` fails closed like the other `PROOFLIX_HOME` files. Monitoring's limits raise their alerts through the same engine (`AlertEngine.fire`): they use these channels and appear in this history with `source: "monitoring"` (no pipeline, task or run).

**Monitoring** (the Monitoring product's Kubernetes tab; admins and users given the `monitoring` tab, who also define limits)

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `/api/monitoring/status` | | `{state, message, source, context, server, last_poll, last_success, interval_seconds, history, ranges}`; `state` is `starting`, `ok`, `not_configured` (no Prometheus, no in-cluster credentials and no usable kubeconfig: `message` says what to do) or `error` (the last sample failed: the last good data stays); `source` is `prometheus` or `metrics-server (in-cluster \| kubeconfig)`; `history` is `{store: postgresql \| memory, keep_seconds, error}`; `ranges` the chart ranges there is history for |
| POST | `/api/monitoring/poll` | | Samples the cluster now (and checks the limits); the status |
| GET | `/api/monitoring/usage?range=` | | `{status, interval_seconds, history, ranges, range, snapshot, series}`: the latest `snapshot` (`cluster`, `nodes`, `namespaces`, `pods`; CPU in cores, memory in bytes, with node allocatable capacity and pod limits, `null` when a container has none) or `null`, and `series` of `cluster`, every node and every namespace over `range` (`1h` default, `6h`, `24h`, `7d`; `[{at, cpu, memory}]`, about 240 points); `422` for a range there is no history for |
| GET | `/api/monitoring/history?key=&range=` | | One series: `cluster`, `node/<name>`, `namespace/<name>` or `pod/<namespace>/<name>`; `422` for any other key or range |
| GET / POST | `/api/monitoring/limits` | `{name, enabled, resource, scope, target, namespace, kind, threshold, severity, channels, sustained_minutes, cooldown_seconds}` | Limits, each with `active` (targets at or above it now: `{target, value, since, firing}`). `resource` `cpu` or `memory`; `scope` `node`, `namespace` or `pod`; `target` and (pods) `namespace` are names or `*` patterns; `kind` `percent` (of a node's allocatable, a pod's limits, or for a namespace the cluster's allocatable) or `absolute` (cores or bytes); empty `channels` = every channel; `422` for an unknown channel |
| PUT / DELETE | `/api/monitoring/limits/{id}` | as above | The limit / `204`; `404` when there is none |
| GET | `/api/monitoring/channels` | | The Alerts tab's channels a limit can name: `[{id, name, kind}]`, never their settings |
| GET | `/api/monitoring/alerts` | | Recent alerts raised by limits (the Alerts history, `source: "monitoring"` only), each with `dismissed: {by, at}` once dismissed |
| POST | `/api/monitoring/alerts/dismiss` | `{ids}` | Mark these alerts (`null`: all of Monitoring's) as seen: kept, with who and when; `404` for an id that isn't a Monitoring alert. Returns `{dismissed}` |

**Sources and history.** metrics-server keeps only its latest sample (it is built for autoscaling), so Prooflix samples the source every 30 s and stores the samples itself: in the object model's database (`PROOFLIX_DATABASE_URL`, table `prooflix_monitoring_sample`: raw samples for 24 hours, then 5-minute averages and peaks for 7 days; older rows are deleted every 5 minutes), or, without a database or while it can't be reached, the last hour in memory. With `PROOFLIX_PROMETHEUS_URL` set, Prometheus is the source: its current values are sampled the same way for the limits, and charts read its own history (`query_range`; the stored samples answer when Prometheus doesn't). Pod CPU from Prometheus is a 5-minute rate. Without node-exporter, a node's usage is the sum of its pods'.

A limit alerts once every sample of a target has been at or above it for `sustained_minutes` (default 2; 0: the first sample), so a single spike doesn't, then not again for that target for `cooldown_seconds` (default 900); sustained crossings in between are counted in the next alert. Limits saved with the earlier `sustained_polls` are read as minutes (30 s each, rounded up). Falling back below records nothing; the target can alert again. Alerts can be dismissed (`POST /api/monitoring/alerts/dismiss` with `{ids}`, or `null` for all): they stay in the history marked with who dismissed them and when. After a restart the minutes are counted again from the first sample. The server reads pod specs only for their containers' limits and keeps nothing else of them.

**Sign-in and users** (with `PROOFLIX_AUTH` on, every other `/api` route answers `401` without a session and `403` for a tab the user doesn't have)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/auth/status` | | `{enabled, setup_needed, user, tabs, products}`: whether sign-in is on, whether the first admin is still to be created, the signed-in user (`{username, role, tabs, visible_tabs, visible_products, disabled, created_at, last_login}`), and the products the server serves (`PRODUCT_TABS` in `auth.py`). A user can open a product when they have one of its tabs |
| GET | `/api/home` | | `{products: {ingestiq?: {runs, failed, running, last_finished}, insightiq?: {types, searchable}, monitoring?: {state, cpu, memory, alerts}}, attention: [{text, href, tone}]}`: the portal home page's live figures, each product's only for a user with a tab that shows them (runs: Pipelines or Ingestion; objects: Objects or Object Model; the cluster: Monitoring). A product whose figures can't be read is left out |
| POST | `/api/auth/setup` | `{username, password}` | Creates the first admin and signs in; `409` once a user exists |
| POST | `/api/auth/login` | `{username, password}` | Sets the session cookie (HttpOnly, SameSite=Lax, Secure behind TLS, 12 hours); `401` for a wrong password or a disabled account, `429` with `Retry-After` after 5 wrong passwords (locked for a minute). `500` when `users.json` exists but can't be read: the server fails closed |
| POST | `/api/auth/logout` | | `204`, cookie removed |
| POST | `/api/auth/password` | `{current, new}` | Changes your own password; other sessions end |
| GET | `/api/users` | | Every user (admins only) |
| POST | `/api/users` | `{username, password, role, tabs}` | `201` the user; `422` when the password lacks 8 characters, a capital letter or a number |
| PUT | `/api/users/{name}` | `{role, tabs, password, disabled}` | The user; a new password or disabling ends their sessions. The last admin can't be demoted, disabled or deleted, nor can you disable or delete yourself |
| DELETE | `/api/users/{name}` | | `204` |

Each API path belongs to the tabs that use it (`TAB_PATHS` in `auth.py`): for example `/api/sql` to the SQL Editor and the Catalog, `/api/runs` to Pipelines and Ingestion; a test fails when a new route belongs to none. Ingestion runs its jobs through `/api/ingestion/jobs/{id}/runs` and its flows through `/api/ingestion/flows/{id}/runs`, not `/api/pipelines`. A flow with a `code` or `pipeline` step can only be saved, previewed, run or deleted by a user who also has the Pipelines tab (`403` otherwise); the step catalog then says `can_code: false` and lists no functions or pipelines. A `search` step (Rebuild fast search) likewise needs the Object Model tab (`ontology`; `can_search`). Only admins can delete a pipeline or one of its steps (`403`), whatever the way (`api/step_rights.py`): the Delete buttons, saving the YAML without the step (a renamed step counts), or saving, replacing or removing the file in the Workspace tab; jobs, flows and exports are deleted on their own screens by users with those tabs. Only admins can save a pipeline with a shell task (`403`), Python tasks may only call functions defined in the workspace's `src/`, and no workspace route or linked folder reaches `PROOFLIX_HOME`.

**Ingestion** (database connections and the jobs that copy their tables into bronze)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/ingestion/kinds` | | `[{kind, label, family, cdc, fields: [{key, label, type, default, required, options, help}]}]`: the connection types (`oracle`, `sqlserver`, `mysql`, `postgresql`; `clickhouse` with `family: "warehouse"`, only exported to; `kafka` with `family: "stream"`; `s3`, `azure`, `gcs` with `family: "storage"`: an endpoint host and port, `use_tls`, a bucket or container in `database`, the key in `user` / `password`, S3's `region`; their `jdbc_url` is `s3://bucket`, `abfs://container@account` or `gs://bucket`), whether Database CDC can read their log (`cdc`: MySQL, PostgreSQL, SQL Server) and the fields each one's form asks for. A Kafka connection has a bootstrap host and port, `security_protocol`, `sasl_mechanism`, an optional user and password, and no database; its `jdbc_url` is `host:port` |
| GET | `/api/ingestion/connections` | | `[{name, kind, host, port, database, user, password, options, jdbc_url}]`; `password` is `********` when set |
| PUT | `/api/ingestion/connections/{name}` | `{kind, host, port, database, user, password, options}` | The connection. `password: "********"` keeps the saved one; `options` holds `connect_by` (Oracle) or `encrypt` / `trust_server_certificate` (SQL Server) |
| DELETE | `/api/ingestion/connections/{name}` | | `204`; `409` while a job uses it |
| POST | `/api/ingestion/connections/{name}/test` | | `{ok, tables, error}` (the password is never in `error`) |
| GET | `/api/ingestion/connections/{name}/folders` | | A storage connection's folders that hold files: `[{name, files, bytes, format, modified}]` (`name` "" for the top of the bucket); `422` for another type, `502` when unreachable. Testing a storage connection counts these folders |
| GET | `/api/ingestion/connections/{name}/topics` | | A Kafka connection's topics: `[{name, partitions, messages}]`; `422` for a database, `502` when unreachable |
| GET | `/api/ingestion/connections/{name}/cdc-check` | | `{ready, checks: [{key, label, ok, detail, fix}]}`: whether Database CDC can read the log (MySQL: binlog on, ROW, FULL row image, replication privileges, retention; PostgreSQL: `wal_level = logical`, REPLICATION, a free slot; SQL Server: an edition with Agent, CDC on for the database, captured tables, the capture job running, read access to the `cdc` schema, retention), with the statement that fixes each missing one |
| GET | `/api/ingestion/connections/{name}/tables` | | `[{schema, name, columns: [{name, type, watermark}]}]`; `watermark` marks date, timestamp and integer columns. `502` when the database can't be reached |
| GET | `/api/ingestion/jobs` | | `{jobs: [{id, name, connection, start_date, tables, schedule, errors}], task_ready, task_module}` |
| PUT | `/api/ingestion/jobs/{id}[?create_only=true]` | `{method, name, connection, start_date, schedule, tables: [{source, target, columns, watermark, keys, format}]}` | The job; writes `pipelines/<id>.yaml` (in the project that has the Spark runtime, `src/runtime/spark_session.py`). `continuous: true` (CDC, Kafka and Cloud storage only) writes a continuous pipeline whose task reads the log or topics every 2 s, and drops the schedule. `method`: `query` (default), `cdc` (every table needs `keys`; MySQL, PostgreSQL or SQL Server only) or `stream` (a Kafka connection; `source` is the topic, `format` `json` or `text`) or `files` (a storage connection; `source` is a folder, "" for the top, `format` `csv`, `json`, `parquet` or `avro`; Reset sets `reload`); `upload` jobs are made only by loading uploaded files (`422` here). `422` when the method and the connection's type don't match; `409` when the id is another pipeline's, or a job of another method, or another job already writes one of its bronze tables. A CDC or Kafka run also refuses a bronze table another pipeline made (no `_change_position` / `_kafka_offset` column) |
| GET | `/api/ingestion/exports` | | `{exports: [{id, name, connection, tables: [{source, schema, table, mode, keys}], schedule, errors}], destinations: [{name, kind, label, default_schema}], task_ready}`. These routes need the Catalog tab too (`403`) |
| PUT | `/api/ingestion/exports/{id}[?create_only=true&replace_existing=true]` | `{name, connection, tables: [{source, schema, table, mode, keys}], schedule}` | The export; writes `pipelines/<id>.yaml`. `source` is `<catalog>.gold.<table>`. `409` with `{code: "tables_exist", tables, message}` when a table is in the database already and isn't this export's own, unless `replace_existing`; `409` when another export writes it; `422` for a view; `502` when the database can't be reached |
| POST | `/api/ingestion/exports/{id}/runs` | | `202` the run |
| DELETE | `/api/ingestion/exports/{id}` | | `204`; the tables in the database stay |
| GET | `/api/ingestion/uploads` | | The tables loaded from uploaded files: `[{table, format, files: [{name, bytes, modified}], job}]` (`job`: `upload_<table>` once loaded) |
| PUT | `/api/ingestion/uploads/{table}/files/{name}[?overwrite=true]` | the file's bytes (any content type) | `201` `{name, bytes, replaced}`: the file saved in `data/_uploads/<table>/`. `422` for a name that isn't plain (letters, digits, spaces, `. _ - ( )`), a format other than csv/tsv, json/jsonl, parquet or avro, another format than the table's files, an empty file or 1000 files; `413` over 1 GiB; `409` when the name is there already without `overwrite` (an overwritten file's old rows stay in bronze until a Replace load), or another ingestion job writes `bronze.<table>` |
| DELETE | `/api/ingestion/uploads/{table}/files/{name}` | | `204`; its rows stay in bronze until a Replace load. `404` when there's no such file |
| POST | `/api/ingestion/uploads/{table}/load` | `{replace}` | `202` the run of the table's job `upload_<table>` (written the first time, in the project with the Spark runtime): the files not in bronze yet, or with `replace` every file again, replacing the table (the job's Reset does the same). `422` with no files; `409` when `upload_<table>` is another pipeline or another job writes the table |
| DELETE | `/api/ingestion/uploads/{table}` | | `204`: deletes the table's files and its job; `bronze.<table>` stays. `409` while it loads, `404` when there's nothing |
| POST | `/api/ingestion/jobs/{id}/runs` | `{from_date, to_date}` | `202 Run`: a normal run with no dates, or one for the rows between two dates (`YYYY-MM-DD`, both included; leave one out for an open side). Each table with a date watermark copies that range and overwrites what bronze has of it: by key columns, else by replacing the range. A job saved before this existed is written again with the `from_date` / `to_date` parameters first. `422` for a backwards range |
| POST | `/api/ingestion/jobs/{job_id}/reset` | | A CDC job runs with `resnapshot` (new snapshots; a PostgreSQL slot is created again), a Kafka job with `replay` (from the start, replacing its tables). A query job forgets its progress: runs it now as a date range from its start date (else `PROOFLIX_START_DATE`, else 1900-01-01) to now, so date-watermark tables copy those rows again and replace them in bronze (merged by key, or the range replaced); `202` with the run, `404` for an unknown job |
| DELETE | `/api/ingestion/jobs/{id}` | | `204` (bronze tables and run history stay; a CDC job's PostgreSQL slot is dropped, since it keeps the database's log). `/runs` with dates is `422` for CDC and Kafka jobs |
| GET | `/api/ingestion/flows` | | `[{id, name, description, parameters, schedule: {cron, timezone, enabled, next_run}, steps, project, errors}]`: the flows (pipelines whose file starts with `# Managed by the Ingestion tab: a flow of steps`), read back from their files. A flow is never listed in `/jobs`, even with one step |
| GET | `/api/ingestion/flows/{id}` | | One flow; `404` when it isn't one |
| PUT | `/api/ingestion/flows/{id}[?create_only=true]` | `{name, description, parameters, schedule, steps}` | `201` or `200` with the flow; writes `pipelines/<id>.yaml` (in its project, else the one with the Spark runtime, else the root). `parameters` are declared like a pipeline's. Each step has `key` (an identifier, unique), `kind`, `after` (the steps it waits for; omitted or `null`: the step before it, `[]`: none), `retries` (0–10), `timeout_seconds`, `description`, and per kind: `ingest`: `method` (`query`, `cdc`, `stream` or `files`), `connection`, `start_date`, `tables` (as a job's, same rules), or `method` `folder` (Shared folder): `pipeline` (one of `folder_readers`) and `tables` (sub-folders, each into the bronze table of its name; `[]`: all of them, new ones included), saved as a `pipeline` task running that pipeline with `tables` and read back as this step; `code`: `entrypoint` (`module:function` in the project's `src/`, as the step catalog lists it) and `arguments`; `pipeline`: `pipeline` and `parameters`. Values may hold `${params.<name>}` and `${tasks.<step>.output.<key>}`. `422` for an unknown connection or one of the wrong type, a function not in `src/` (or a platform task, or `ctx` as an argument), a step after a later one, two steps writing one bronze table, a source table ingested twice (the same connection and source in two rows), a flow running itself, and every whole-workspace validation error (unknown pipeline, undeclared or missing parameters, bad references, call cycles); `409` when the id is another pipeline's, or a job or another flow writes one of its bronze tables (and a job can't take a flow's tables either) |
| POST | `/api/ingestion/flows/{id}/preview` | `{name, description, parameters, schedule, steps}` | `{yaml, errors}`: the file saving would write and every problem saving would refuse (`[]`: it can be saved), without saving; the editor's **Validate** and **View YAML** |
| DELETE | `/api/ingestion/flows/{id}` | | `204` (run history stays); `409` while a pipeline calls it |
| POST | `/api/ingestion/flows/{id}/runs` | `{parameters}` | `202 Run`; the values are checked against the flow's declarations (`422` lists every bad one) |
| GET | `/api/ingestion/step-catalog[?flow=<id>]` | | `{project, functions: [{entrypoint, module, name, file, line, description, arguments: [{name, type, required, annotation, default, default_text}], takes_ctx, outputs}], pipelines: [{id, name, description, is_flow, parameters}], problems, ingest_ready, can_code, can_search, search_types: [{api_name, table}]}`: what a flow's steps can call. `search_types`: the published object types with Fast search on (empty without the Object Model tab). `folder_readers`: `[{id, name, source_dir, file_format}]`, the pipelines a Shared folder step can run (valid, not flows, with `source_dir` and `tables` parameters, like Bronze), listed with the Ingestion tab alone. `functions`: the public top-level functions of the project's `src/` (the flow's project with `flow`, else the one new flows go to), read with `ast` and never imported; an argument's `type` (`string`, `integer`, `number`, `boolean`, `date`, `list`, `object` or `any`) comes from its type hint, a default that is an expression is `default_text`, `ctx` is left out; `outputs` are the keys of its newest successful run's output. `pipelines`: every valid pipeline but `flow`, with its declared parameters. `problems`: source files that couldn't be read (syntax errors, over 1 MB) |

The Ingestion tab runs jobs through `POST /api/ingestion/jobs/{id}/runs` (no dates: a normal run). Tables list `primary_key` (from the database) and job tables take `keys`: the columns that identify a row, so rows already in bronze are overwritten (Delta MERGE) instead of appended.

**System parameters** (see [Configuration](#configuration))

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/system/parameters` | | `[{name, value, default, source, description, editable, kind, saved, restart_needed, live}]`: `value` is what the server uses now, `source` is `saved`, `environment` or `default`, `kind` is `folder`, `date` or `text`, `saved` the edited value and `restart_needed` whether it differs from what is in use |
| PUT | `/api/system/parameters/{name}` | `{value}` | The list. Saves the value to `<PROOFLIX_HOME>/parameters.json` after checking it (`422` with the reason); `null` or `""` removes it. `400` for `PROOFLIX_HOME`, `409` without a home folder. |
| POST | `/api/system/restart` | | The list. Reads the parameters again and rebuilds the registry and every service, without stopping the process. `409` while runs are going. `PROOFLIX_CORS` still needs a process restart. |

**SQL and catalog** (DuckDB over the Parquet files of the active workspace's `data/` folders and the catalog folder)

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/catalog` | | Schemas and their tables, with columns and row counts |
| GET | `/api/sql/tables` | | Every table with its SQL name (`qualified`), source file, row count and columns; used for completion |
| POST | `/api/sql/statements` | `{sql}` | `{statements: [{sql, start, end}]}`: a script's statements, cut at each `;` DuckDB's tokenizer sees (not one in a string, quoted name or comment), each without its `;` and a comment after it, with where its part of the script starts and ends (at its `;`) in UTF-16 code units, the browser's count; parts with only comments are skipped; at most 50 (`400`). A statement that doesn't parse comes back too (running it says why). The editor runs the one at the cursor, or all, each through `/query` |
| POST | `/api/sql/query` | `{sql, limit}` | `{columns, rows, row_count, truncated, elapsed_ms}`: one read-only `SELECT` (a trailing `;` and comment are allowed) |
| POST | `/api/catalog/import` | `{schema, files, overwrite}` | Adds CSV or JSON files as Parquet tables |
| GET | `/api/catalog/export?table=&schema=&format=` | | A table as CSV, or a ZIP (Parquet) of a table, a schema or the whole catalog |
| DELETE | `/api/catalog/schemas/{schema}?mode=hide\|delete` | | Drops a schema. `hide`: the Catalog and the SQL Editor's table list stop showing it (its data stays and it can still be queried by name), saved in `<workspace>/.prooflix/catalog.json`. `delete`: permanently deletes the folder (or file) of each of its tables and the folders left empty; other files are kept and Unity Catalog is not touched. Streaming checkpoints are not deleted either (Prooflix doesn't know where a workspace keeps them), so a pipeline that streams from a deleted table fails until its checkpoint is removed. With `PROOFLIX_AUTH` on, `delete` is for admins only (403) |
| DELETE | `/api/catalog/catalogs/{catalog}?mode=hide\|delete` | | Drops every schema of a catalog (a tenant such as `tenant1`) the same way; `delete` also removes the folders left empty up to the data lake folder. Returns the schemas and the deleted tables (qualified) |
| GET | `/api/catalog/hidden` | | Names of the hidden schemas |
| DELETE | `/api/catalog/hidden/{schema}` | | Shows a hidden schema again (204; 404 if it isn't hidden) |

The workers of distributed runs call `/api/worker/*` (`register`, `package`, `next`, `heartbeat`, `calls/{id}`,
`calls/{id}/connections/{name}`) with their run's bearer token. A user's session, an admin's included, is refused with `401`; in local mode they
answer `404`.

### External trigger API

Systems outside Prooflix (a scheduler such as Airflow, CI, another service) start pipelines through
`/api/v1`. It is signed in with a personal token of the `pipelines` scope, not the browser session:
`Authorization: Bearer pfx_...`. A user creates one in IngestIQ (a pipeline's **API** tab). It acts as that
user, who needs the Pipelines tab, and it may be limited to some pipelines: the others and their runs then
answer `404`. A pipelines token doesn't open the MCP server, and an MCP token doesn't open `/api/v1`. With
users off (`PROOFLIX_AUTH` false) no token is needed. Calls are limited to 60 a minute per token (`429` with
`Retry-After`).

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/v1/pipelines/{id}` | | `{id, name, valid, errors, parameters: {name: {type, default, required, description, choices, pattern}}, runs_url}` |
| POST | `/api/v1/pipelines/{id}/runs` | `{parameters}` (optional) | `202 {run_id, pipeline, status, trigger: "api", triggered_by, parameters, created_at, started_at, ended_at, error, outputs, tasks, status_url}`. `parameters` are the values used: converted to their type, defaults filled in. `422 {detail:{errors}}` for a missing required value, an unknown name, a wrong type or a choice not allowed (every problem listed), `404` for an unknown pipeline or one the token isn't for |
| GET | `/api/v1/runs/{run_id}` | | The same shape: `status` is `PENDING`, `RUNNING`, then `SUCCEEDED`, `FAILED` or `CANCELLED`; `tasks: {key: {status, attempt, started_at, ended_at, error}}` |
| POST | `/api/v1/runs/{run_id}/cancel` | | The run; `409` once it has ended or when it runs on another server |
| GET, POST | `/api/trigger-tokens` | POST `{name, days, pipelines}` (`pipelines`: ids, or null for every pipeline) | GET `{tokens, users, days, admin, base_url}` (`?everyone=true`: everyone's, admins); POST returns the token once (`token`). Browser session, Pipelines tab. `409` while users are off; at most 10 per user |
| DELETE | `/api/trigger-tokens/{id}` | | Revokes the user's own pipelines token (an admin: anyone's) |

`401` for a missing, wrong, expired or revoked token or a disabled user, and `403` for a user without the
Pipelines tab. Runs started here show in the GUI with trigger `api` and who started them (`triggered_by`).

```bash
curl -X POST https://prooflix.example.com/api/v1/pipelines/daily_orders/runs \
  -H "Authorization: Bearer $PROOFLIX_TOKEN" -H 'Content-Type: application/json' \
  -d '{"parameters": {"run_date": "2026-12-01"}}'
# {"run_id": "20261202-...", "status": "PENDING", "status_url": "https://.../api/v1/runs/20261202-...", ...}

curl -H "Authorization: Bearer $PROOFLIX_TOKEN" https://prooflix.example.com/api/v1/runs/20261202-...
```

### AI Assist

Claude helps where something failed, and only after the user agrees. The Claude account (API key, model,
effort) is in `PROOFLIX_HOME/ai_assist.json` (mode 600); with no key saved, the server's `ANTHROPIC_API_KEY`
is used. The key never leaves the server: responses carry only its kind and last four characters.

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/ai-assist/status` | | `{ready, enabled, model}`, for any signed-in user |
| GET | `/api/ai-assist/settings` | | The settings without the key: `key_source`, `key_hint`, `key_prefix`, `key_saved_at`, and the models with their prices per million tokens (admins only) |
| PUT | `/api/ai-assist/settings` | `{enabled, model, effort, api_key, remove_key}` | The settings; an empty `api_key` keeps the saved one (admins only) |
| POST | `/api/ai-assist/settings/test` | | `{ok, model, display_name}`: the key can see the model; uses no tokens (admins only) |
| POST | `/api/ai-assist/sql/fix` | `{sql, error}` | `{diagnosis, explanation, fixed_sql, confidence, runnable, problem, model}`. Sends the query, the error and the catalog's table and column names (no rows); the fix is checked to be one read-only `SELECT` and is never run here (SQL Editor users) |
| POST | `/api/ai-assist/sql/write` | `{request, current_sql}` | `{sql, explanation, runnable, problem, model}`: one SELECT for what the user described in words (or the editor's query changed as asked). Sends the description, the editor's query and the catalog's table and column names (no rows); checked to be one read-only `SELECT` and never run here (SQL Editor users) |
| POST | `/api/ai-assist/runs/{id}/explain` | | `{diagnosis, failed_task, steps, confidence, model}` for a failed run (`409` otherwise). Sends the run and its sub-runs: parameters, each task's status and error, and the last 40 lines each task printed, with values that look like passwords, tokens or keys masked. Nothing is changed or re-run (Pipelines and Ingestion users) |
| POST | `/api/ai-assist/ask` | `{question, page, error, turns: [{question, answer}]}` | `{answer, can_fix, open_screen, model}`: a question from the AI Assist panel on any screen. `can_fix` is true only when a setting change might fix the problem (the panel then offers Fix it); `open_screen` is a tab id to offer a button to, or `""`. Sends the screen's name, the error it shows (if any) and up to 20 earlier questions and answers, with values that look like secrets masked; no data, files or runs. Any signed-in user; `413` over 2,000 characters, `422` when empty |
| POST | `/api/ai-assist/fix` | `{page, error, turns}` | `{summary, changes: [{name, current, value, reason, live}], steps, model}`: System tab settings to change and steps to do by hand that would fix what a screen shows, for the user to review. Sends the screen's name, its error, the conversation and the editable parameters without secrets (secret parameters are never sent or changed). Nothing is saved: the client applies each change with `PUT /api/system/parameters/{name}`, then `POST /api/system/restart`. System tab users only (`403`); `422` when there is no error or conversation yet |
| POST | `/api/ai-assist/runs/{id}/fix` | `{explanation}` (optional) | `{summary, changes: [{path, reason, before, after, modified, problems}], model}`: changes to the workspace files behind a failed run that would fix it, for the user to review. Sends the run (masked), the YAML of each pipeline in it and the Python files its python tasks call; files that look like they hold secrets are left out. A changed pipeline's YAML is checked by the validator (`problems`). Nothing is saved: the client applies each change with `PUT /api/workspace/file` and its `modified`. Needs the Workspace tab when users are on (`403`); `422` when there are no files to change |
| POST | `/api/ai-assist/runs/{id}/ask` | `{question, explanation, turns: [{question, answer}]}` | `{answer, model}`: a question about a failed run, before or after `/explain` (`explanation` is optional). The run is sent again as for `/explain` (masked), then the explanation if given and up to 20 earlier questions and answers; values that look like secrets in the questions are masked too. A question is at most 2,000 characters (`413`); `422` when empty, `409` if the run didn't fail. Nothing is changed or re-run (Pipelines and Ingestion users) |

Claude's errors become readable ones: a rejected key (`400`), an account out of credit (`402`), the rate
limit (`429`), Claude unreachable (`502`), or AI Assist off or without a key (`409`).

### Workspaces

Workspaces live in the workspaces folder (`PROOFLIX_WORKSPACES`, default
`<repo>/workspaces`): every sub-folder with `pipelines/` is a workspace, listed
by name. Workspaces created or opened elsewhere are added to the list.

Exactly one workspace is active: pipelines, runs (in its own
`.prooflix/runs`) and schedules come from it. Until another is chosen it is the
default: `PROOFLIX_WORKSPACE` if set, otherwise the first workspace in the
folder; an empty folder gets a `default` workspace. The server saves the active
workspace at startup and on every switch, so a workspace created later that
sorts first doesn't take over; if the saved folder has gone it falls back to the
default.

Switching stops the scheduler, builds fresh services for the new folder and
starts the scheduler again, without a restart; it is refused while runs are
going. The catalog folder is shared by all workspaces (`catalog/` next to the
workspaces folder, or `PROOFLIX_CATALOG`). The CLI (`prooflix run`, `validate`)
uses the active workspace, or `--workspace`.

## Configuration

The server itself doesn't use Spark. Pipeline code can: the `spark` extra
(`uv sync --extra spark`) installs PySpark, and the image adds Java 17 and the
Spark packages (see [deployment.md](deployment.md)). The `PROOFLIX_SPARK_*` and
`PROOFLIX_UC_*` variables the Helm chart sets are read by that pipeline code,
not by the server.

Every setting is a **system parameter**: an environment variable read when the
server starts. The **System** tab lists them all with the value in use, the
default and where it comes from, and edits them:

* An edited value is checked (folders must exist, numbers must be in range and
  so on), then saved to `<PROOFLIX_HOME>/parameters.json`. It **wins over the
  environment variable**, including one set by Helm.
* It is used after a restart: **Restart server** in the System tab reads the
  parameters again and rebuilds every service without stopping the process
  (refused while runs are going), and so does a normal process restart. Until
  then the row shows the value it will switch to.
* Removing the edited value goes back to the environment variable, or the
  default.
* `PROOFLIX_HOME` is set with the environment variable only, since edited values
  are saved in it. `PROOFLIX_CORS` is applied only when the process itself
  restarts.

| Variable | Default | Meaning |
|---|---|---|
| `PROOFLIX_WORKSPACES` | `<repo>/workspaces` | Folder of workspaces: each sub-folder with `pipelines/` is a workspace |
| `PROOFLIX_WORKSPACE` | first workspace in the folder | Default workspace, used until another one is made active |
| `PROOFLIX_MAX_DEPTH` | `10` | Maximum sub-pipeline nesting depth (1 to 100) |
| `PROOFLIX_CORS` | `http://localhost:5173,http://127.0.0.1:5173` | Allowed browser origins, comma-separated |
| `PROOFLIX_CATALOG` | `<workspaces>/../catalog` | Catalog folder for datasets outside projects |
| `PROOFLIX_SCHEDULER` | `1` (on) | `0` / `off` stops pipelines running on their schedules |
| `PROOFLIX_AUTH` | `1` (on) | Users and sign-in: every `/api` call needs a signed-in user, who reaches only the APIs of their tabs. `0` turns it off. Environment variable only (the System tab shows it but can't change it) |
| `PROOFLIX_START_DATE` | unset (all data) | Where data processing starts when the system is initialized: a pipeline with no checkpoint yet processes data from this date on. ISO 8601 date (`2026-01-01`) or time, stored as UTC. Pipelines read it as `ctx.start_date`, `${system.start_date}` or, in shell tasks, `$PROOFLIX_START_DATE` (see [pipelines.md](pipelines.md#references-)) |
| `PROOFLIX_HOME` | `~/.prooflix` | Server-wide state: the workspace list, the active workspace (`workspaces.json`) and the edited parameters (`parameters.json`). Environment variable only. |
| `PROOFLIX_SOURCE_DATA` | unset | Default source data folder (raw files pipelines read): every workspace's `source/` links there, unless the workspace chose its own (`<workspace>/.prooflix/settings.json`) |
| `PROOFLIX_EXTERNAL_FOLDERS` | on; off in Kubernetes | Data loaded from a folder stays outside the project tree: the source data folder and the data lake must be outside the workspaces and any git checkout. A folder inside can't be chosen (`400`), and a pipeline with a `source_dir` parameter (Bronze) doesn't start (`422`). A folder in use from before stays linked, so its tables can still be read. Environment variable only |
| `PROOFLIX_DATABASE_URL` | unset (actions, versions and audit off) | PostgreSQL of InsightIQ's object model, `postgresql://host:5432/db` (no user or password in it) |
| `PROOFLIX_DATABASE_USER` / `_PASSWORD` | none | Its user; the password is never shown in the System tab |
| `PROOFLIX_SEARCH_URL` | unset (search reads the lake) | OpenSearch of the object model's fast search, e.g. `http://localhost:9200` |
| `PROOFLIX_SEARCH_USER` / `_PASSWORD` | none | For an OpenSearch with its security on; the password is never shown |
| `PROOFLIX_PROMETHEUS_URL` | unset (metrics-server) | Prometheus that Monitoring reads Kubernetes CPU and memory, and their history, from; it needs kube-state-metrics, the kubelet's cAdvisor metrics and node-exporter |
| `PROOFLIX_PROMETHEUS_USER` / `_PASSWORD` / `_TOKEN` | none | Basic sign-in, or a bearer token; the password and token are never shown |
| `PROOFLIX_DATA_LAKE` | unset | Default data lake folder (bronze, gold, checkpoints; read by the catalog and SQL): every workspace's `data/` links there, unless the workspace chose its own |
| `PROOFLIX_COMPUTE` | `local` | Where Python tasks run: `local`, in the server, or `kubernetes`, each run in a worker pod with its own Spark (see [Distributed runs](#distributed-runs)). This and the next three are environment variables only; the chart sets them (`compute.enabled`) |
| `PROOFLIX_COMPUTE_NAMESPACE` | none | Namespace the workers are created in |
| `PROOFLIX_COMPUTE_IMAGE` | none | Image of workers and Spark executors (`prooflix-spark`) |
| `PROOFLIX_COMPUTE_CONFIG` | none | JSON file with the compute profiles and the workers' volumes (`prooflix/compute.py` describes it) |
| `PROOFLIX_MAX_WORKERS` | `1` | Runs with a worker at the same time; others wait. Raise it only when the shared folder passed `prooflix storage-check` |

## Security note

Python and shell tasks run with the server's operating-system permissions,
and anyone who can reach the API can edit and run pipelines, list the
server's folders and create folders in them. The server binds
to `127.0.0.1` by default and has **no authentication** in this milestone. Do
not expose it on a network until authentication is added.

## Testing

```bash
cd products/ingestiq/server
uv run pytest
```

The suite covers templating, every validation rule, execution (sub-pipeline
output flow, failure propagation, retries, timeouts, cancellation in both
directions, depth limit, persistence and recovery), cron parsing and the
scheduler (including second-level schedules and DST), workspaces (creating,
switching, persistence, the workspaces folder), the SQL and catalog API, task
code, distributed runs (`test_run_workers.py`: real worker processes, with a stand-in for Kubernetes), the log
store of shared folders (needs a JDK 17), and the REST API end to end against a copy of the sample workspace in
`tests/fixtures/sample_workspace/`.
