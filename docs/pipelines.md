# Pipelines

A pipeline is a set of **tasks** connected by dependencies (a DAG). A task can
run Python code, run a shell command, or call **another pipeline** as a
sub-pipeline. Pipelines are YAML files in a project's `pipelines/` folder; the
file name without `.yaml` is the pipeline **id**.

## Projects

Workspaces live in `workspaces/` (one folder each); the server runs pipelines
from the active one. A workspace holds **projects**: the workspace folder itself
(it has `pipelines/` and `src/`), plus each top-level folder in it with a
`pipelines/` folder (copied in by hand, or a workspace brought in with **Workspace → Import Workspace**). A
project keeps the Python code its pipelines call in its own `src/`, and its
data in `data/`.

```text
workspaces/
  my-workspace/
    pipelines/daily.yaml         -> id "daily"
    src/jobs/orders.py           -> entrypoint jobs.orders:extract
    my-project/                  imported project
      pipelines/pipeline1.yaml   -> id "pipeline1"
      src/hello_jobs/hello.py    -> entrypoint hello_jobs.hello:run
```

* Pipeline ids must be unique across projects; a duplicate is a validation error.
* A pipeline can call a pipeline from another project by id.
* `python` tasks import code from their own project's `src/`; `shell` tasks run
  in the project folder.
* Anything a `python` task prints is captured as that task's log (its
  printout in the UI) and still written to the server's terminal.

## File format

```yaml
# <project>/pipelines/daily_orders.yaml  ->  id "daily_orders"
name: Daily orders                 # optional display name (defaults to the id)
description: Ingest and transform  # optional

parameters:                        # declared parameters (see Parameters below)
  run_date: "2026-01-01"           # short form: a default value
  tenant_id:                       # long form: a typed declaration
    type: identifier
    default: tenant1
    required: true
    description: Tenant whose catalog the run writes

tasks:
  - key: ingest                    # unique within the pipeline, identifier-like
    type: pipeline                 # python | shell | pipeline
    pipeline: ingest_orders        # id of the pipeline to call
    parameters:
      run_date: ${params.run_date}

  - key: transform
    type: pipeline
    pipeline: transform_orders
    depends_on: [ingest]           # runs after ingest succeeded
    parameters:
      input_path: ${tasks.ingest.output.path}

  - key: report
    type: shell
    depends_on: [transform]
    command: echo "revenue ${tasks.transform.output.total_revenue}"

outputs:                           # returned to a calling pipeline
  total_revenue: ${tasks.transform.output.total_revenue}

schedule:                          # optional: run on a cron schedule (see Schedules)
  cron: "0 6 * * *"
```

### Fields common to all tasks

| Field | Type | Default | Meaning |
|---|---|---|---|
| `key` | string | required | Unique task id. Letters, digits, `_`; must not start with a digit. |
| `type` | `python` \| `shell` \| `pipeline` | required | Task kind |
| `description` | string | | Shown in the graph |
| `depends_on` | list of keys | `[]` | Tasks that must succeed first |
| `reads`, `writes` | lists of table names | `[]` | The tables the task reads and writes (`silver.accounts`, `${params.x}` allowed), for InsightIQ's **Lineage** only: they change nothing in a run. A task with neither has its tables guessed from its parameters and names |
| `retries` | int 0-10 | `0` | Extra attempts after a failure |
| `timeout_seconds` | number | none | Fail the attempt after this long |

### `python` task

```yaml
- key: extract
  type: python
  entrypoint: jobs.orders:extract     # module:function inside the project's src/
  parameters:                         # passed as keyword arguments
    source_file: data/orders.csv
```

```python
# <workspace>/src/jobs/orders.py
def extract(source_file: str, ctx) -> dict:
    ctx.log("reading")                       # appears in the task log
    path = ctx.workspace / source_file       # the project folder as a Path
    return {"path": "...", "row_count": 10}  # must be JSON-serializable
```

* `ctx` is optional; declare it to receive a `TaskContext` (`run_id`,
  `root_run_id`, `pipeline`, `task_key`, `attempt`, `workspace` (the project
  folder), `start_date`, `log()`).
* `ctx.start_date` is the system start date (`PROOFLIX_START_DATE`) as a UTC
  `datetime`, or `None` for all data. Use it where processing starts when the
  system is initialized, for example the first checkpoint of an incremental
  load:

  ```python
  since = read_checkpoint(path) or ctx.start_date or datetime(1970, 1, 1, tzinfo=timezone.utc)
  ```
* `ctx.connection("bankdb")` returns a database connection defined in the
  Ingestion tab: `kind`, `host`, `port`, `database`, `user`, `password`,
  `options`, `driver` (JDBC class) and `jdbc_url`, so passwords never appear in
  pipeline YAML. Ingestion jobs use it to read the database with Spark over JDBC.
* Plain functions run in a worker thread; `async def` functions run on the
  event loop.
* A module is re-imported when its file changes, so code edits apply to the
  next run without restarting the server.
* The return value becomes the task **output**.

### `shell` task

```yaml
- key: report
  type: shell
  command: ./scripts/report.sh ${params.run_date}
  env:
    TARGET: ${params.target}
```

Runs with `/bin/sh` and the project folder as working directory, with the
server's environment plus `env`; when the system start date is set it is also in
`$PROOFLIX_START_DATE` (a task's own `env` wins). Each output
line goes to the task log. A non-zero exit code fails the task. The output is
`{"exit_code": 0, "stdout": "<last 10 000 characters>"}`.

### Pipelines written by the Ingestion tab

Ingestion jobs and **flows** are pipelines too, generated by the Ingestion tab: their first line says so, and saving them there rewrites the file. A flow (`# Managed by the Ingestion tab: a flow of steps`) is made of the three task types above: an Ingest tables step is a `python` task calling a platform task, a workspace-code step a `python` task calling a function in the project's `src/`, and a pipeline step a `pipeline` task. See [ingestion-flows-design.md](ingestion-flows-design.md).

### Ingestion steps in a pipeline

On a pipeline's **Graph** tab, **Add ingestion step** adds one of the Ingestion tab's methods as a step: a database (new rows by a watermark), Database CDC, Kafka, cloud storage, or the shared folder (a run of the pipeline that reads it, Bronze). A step's ⋯ menu has **Edit ingestion**, which can also switch its method. It is the same task a flow's step makes, written by hand it looks like this:

```yaml
- key: ingest_bankdb
  type: python
  entrypoint: prooflix.tasks.jdbc_ingest:run
  parameters:
    connection: bankdb
    tables:
      - {source: core.loans, target: loans, watermark: updated_at, keys: [id]}
    tenant_id: ${params.tenant_id}   # the tenant's catalog; without it, the default one
```

* Only that step's lines (and the `depends_on` of the steps around it) change in the file; comments elsewhere stay. A file laid out in a way the edit can't handle is refused, unchanged.
* When the pipeline has a `tenant_id` parameter the step writes that tenant's catalog. **Database CDC doesn't**: its position in the database's log is kept once for a pipeline, so it writes the default catalog.
* A bronze table is ingested once: a step is refused when another step, job, flow or pipeline already writes its table.
* Pipelines made by another screen (jobs, flows, exports) are changed there. Uploads and continuous jobs stay in the Ingestion tab.
* Needs the Pipelines and the Ingestion tab.

### `pipeline` task (sub-pipeline)

On the **Graph** tab, **Add pipeline step** writes this task: choose the pipeline, its parameters and its place.

```yaml
- key: ingest
  type: pipeline
  pipeline: ingest_orders
  parameters:
    run_date: ${params.run_date}
```

* Starts a **child run** of `ingest_orders` with the given parameters, merged
  over the callee's defaults.
* The task succeeds when the child run succeeds. Its output is the child's
  `outputs` mapping.
* A child can call further pipelines (nesting depth is limited, 10 by default).
* Cancelling the parent cancels the child. Cancelling only the child fails the
  parent task.

```mermaid
sequenceDiagram
    participant P as daily_orders run
    participant T as task "ingest"
    participant C as ingest_orders run (child)

    P->>T: dependencies satisfied, start
    T->>T: resolve ${...} in parameters
    T->>C: prepare (validate, parent_run_id, depth+1)
    T->>C: execute in its own asyncio task
    C->>C: run extract -> validate
    C->>C: resolve outputs
    C-->>T: SUCCEEDED, outputs {path, row_count, rejected}
    T-->>P: task output = child outputs
    P->>P: start "transform" with ${tasks.ingest.output.path}
```

## Parameters

A parameter is declared in one of two forms. The **short form** is just a default
(`run_date: "2026-01-01"`): any value is accepted, as given. The **long form** is a
mapping with a `type` and only these keys:

| Key | Meaning |
|---|---|
| `type` | `any`, `string` (at most 1000 characters), `identifier`, `integer`, `number`, `boolean`, `date` (`YYYY-MM-DD`), `list` or `object` |
| `default` | used when a run gives no value (or an empty one); checked against the type when the file is loaded |
| `required` | `true`: a run must end up with a value, from the run or the default |
| `description` | shown under the field in the run form |
| `choices` | the allowed values (the form shows a list) |
| `pattern` | a regular expression the whole text must match (`string` and `identifier` only) |

An **identifier** is a short lowercase identifier: a letter, then lowercase
letters, digits or `_`, at most 32 characters (`tenant1`). It is safe in folder
names, catalog names and SQL, so use it for any value that reaches them, such as a
tenant ID. An object default whose keys include `type` needs the long form
(`{type: object, default: {...}}`).

Every run, whether started from the UI, the API, the CLI, a schedule or a parent
pipeline, has its values checked before it starts: text is converted to the
declared type (`"12"` becomes `12` for an integer, since forms send text), and any
problem is a `422` that lists every invalid value, so nothing runs with a bad
value. The run records the values it used (`parameters`), defaults included.

In the UI, **Run** starts a run with the defaults. The arrow on the right of Run
opens a menu with **Run with parameters…**: a small panel with one field per
parameter (its type, default and description, a required mark, and a preview
check of identifiers, whole numbers and patterns) and its own **Run**. A pipeline
with a required parameter that has no default opens the panel on Run.

## References: `${...}`

| Reference | Value |
|---|---|
| `${params.<name>}` | Parameter value for this run |
| `${tasks.<key>.output}` | Whole output of an upstream task |
| `${tasks.<key>.output.<field>.<0>...}` | A field, or a list index, inside that output |
| `${run.id}`, `${run.pipeline}` | Current run id / pipeline id |
| `${system.start_date}` | The system start date (`PROOFLIX_START_DATE`, System tab) as an ISO 8601 UTC time, or empty / `null` when it is not set |

* If a value is **exactly** one reference, it keeps its type (number, list,
  object). Inside a longer string it is inserted as text (objects as JSON).
* References are allowed in `parameters` (python and pipeline tasks), `command`
  and `env` (shell tasks) and in `outputs`.
* Other `${...}` text, such as shell variables like `${HOME}`, is left
  unchanged.

## Validation rules

Validation runs when the server lists or loads pipelines, before every run,
and when the UI's **Validate** or **Save** buttons are used.

**Per file**

1. Valid YAML, top level is a mapping, and the file name is a valid id
   (`[a-z0-9][a-z0-9_-]*`).
2. Schema: known fields only, required fields present, valid `type`, `entrypoint` format.
3. Task keys are unique, every `depends_on` exists, and the task graph has no cycle.
4. `${params.x}` names a declared parameter. Parameter declarations are valid
   (known type, a default of that type, `pattern` and `choices` consistent), and
   an enabled schedule doesn't leave a required parameter without a default.
5. `${tasks.k.output}` names a task that is an **upstream dependency**
   (direct or indirect) of the task using it.

**Across the workspace**

6. Every called pipeline exists and is itself valid.
7. Parameters passed to a sub-pipeline are declared by that sub-pipeline, its
   required parameters without a default are passed, and literal values (without
   `${...}`) match their declared type.
8. No recursive calls: `a -> b -> a` and `a -> a` are rejected, with the
   cycle path in the error.

An invalid pipeline cannot be run. It is still listed so you can fix it.

## Compute profiles

When runs are distributed (`PROOFLIX_COMPUTE=kubernetes`, see [deployment.md](deployment.md#pipelines-on-many-machines)), a pipeline says how
much compute it needs by name. In local mode both blocks are ignored.

```yaml
compute:
  profile: large          # a profile of the Helm values (compute.profiles); left out: the default profile
  max_executors: 20       # optional, up to the profile's maximum
connections: [bankdb]     # connections its code uses that no task parameter names
```

A sub-pipeline runs in its parent's worker, so the profile of the run you start decides. If that pipeline has none, the largest that
its sub-pipelines name is used.

Task code needs no change when it reads and writes through Spark and `ctx`. A file written elsewhere, such as `/tmp`, is gone when the run ends.

## Run semantics

```mermaid
stateDiagram-v2
    [*] --> PENDING
    PENDING --> RUNNING: dependencies succeeded
    PENDING --> SKIPPED: an upstream task failed / was skipped
    PENDING --> CANCELLED: run cancelled
    RUNNING --> SUCCEEDED
    RUNNING --> RUNNING: failed, retries left
    RUNNING --> FAILED: failed, no retries left / timeout
    RUNNING --> CANCELLED: run cancelled
    SUCCEEDED --> [*]
    FAILED --> [*]
    SKIPPED --> [*]
    CANCELLED --> [*]
```

* Independent tasks run **concurrently**.
* A failure skips everything downstream of it, but independent branches still
  finish (like Databricks' default "all succeeded" rule).
* A run is `SUCCEEDED` only if every task succeeded and the `outputs` resolved.

## Schedules

A pipeline runs on a schedule when its YAML has a `schedule:` block (the
Trigger card on the pipeline's page writes it for you):

```yaml
schedule:
  cron: "*/15 * * * * *"   # every 15 seconds
  timezone: UTC            # optional, default UTC
  enabled: true            # false pauses it
```

`cron` takes the standard five fields, `minute hour day-of-month month
day-of-week`, or six with a leading **seconds** field for schedules finer than
a minute:

| Cron | Runs |
|---|---|
| `*/15 * * * * *` | every 15 seconds |
| `*/10 * * * * *` | every 10 seconds |
| `* * * * *` | every minute |
| `*/15 * * * *` | every 15 minutes |
| `30 2 * * *` | every day at 02:30 |
| `0 9 * * 1-5` | weekdays at 09:00 |

The server checks schedules every second. A due run is skipped (not queued) if
the previous run of the pipeline is still going, and times missed while the
server was down are not run afterwards.
