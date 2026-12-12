# Ingestion flows: design

Status: **phases 1 and 2 built** (the server: flows, their YAML, the step catalog, their routes and a preview; the GUI: the Flows tab of the Ingestion page, beside Sources, with its list and the flow editor). Code and pipeline steps need the Pipelines tab as well as Ingestion. A fourth kind, **Rebuild fast search** (`search`), brings the Object Model's fast-search indexes up to date (`prooflix.tasks.fast_search:rebuild` through the server's indexer: new Delta versions only by default, or from scratch); it needs the Object Model tab. This document describes **flows** in IngestIQ's
Ingestion tab: an ingestion job made of several ordered **steps**, where a step can ingest
tables, run the workspace's own Python code, or run another pipeline with parameters.

The images are in [images/ingestion-flows/](images/ingestion-flows/), drawn by its `draw.py`
(`python3 docs/images/ingestion-flows/draw.py docs/images/ingestion-flows`).

![Ingestion flows, end to end](images/ingestion-flows/overview.svg)

## 1. Why flows

An ingestion job today does one thing: copy tables (or topics, or files) into bronze. Real
loads often need more around that copy, in a fixed order, on one schedule:

- ingest a database, then run custom code that cleans or enriches what was loaded;
- then build silver tables by running an existing pipeline with this run's values;
- all of it started, scheduled, stopped and followed as one job.

A flow is that job, built in the Ingestion tab without writing YAML.

## 2. The key decision: a flow is a generated pipeline

The pipeline engine already has everything a flow needs: tasks in a DAG, `depends_on`,
retries, timeouts, cron schedules, typed parameters, `${...}` references to earlier tasks'
outputs, and sub-pipelines as child runs (see [pipelines.md](pipelines.md)). An ingestion job
is already stored as a generated pipeline with one task ([`ingestion.py`](../products/ingestiq/server/prooflix/ingestion.py)).

So a flow is an ingestion job with several steps, saved as a generated pipeline YAML
(principle 4). **The engine does not change.** Runs, schedules, Stop, alerts and the Runs
screens work as they do for every pipeline. The new work is:

1. the flow's spec and its YAML generator;
2. a **step catalog** route: the workspace functions and pipelines a step can call;
3. the flow editor in the GUI.

## 3. Step types

"Custom code" means the **workspace's own code**: Python functions in a project's `src/`.
The engine already runs those, and only those (principle 14), as `python` tasks.

| Step in the GUI | Generated task | What it runs |
|---|---|---|
| **Ingest tables** (database, CDC, Kafka, folder, cloud) | `python` | The method's platform task (`prooflix.tasks.jdbc_ingest:run`, ...) |
| **Run workspace code** | `python` | `entrypoint: <module>:<function>` in the project's `src/` |
| **Run pipeline** | `pipeline` | Another pipeline, with parameters, as a child run |
| **Rebuild fast search** | `search` | The Object Model's fast-search indexes of some or all types: new Delta versions only, or from scratch |

![The three step types and the task each one becomes](images/ingestion-flows/step-types.svg)

### Generated YAML

```yaml
# Managed by the Ingestion tab: do not edit by hand
name: Daily bank flow
parameters:
  run_date: {type: date, required: true}
schedule: {cron: "0 2 * * *"}
tasks:
  - key: ingest_core
    type: python
    entrypoint: prooflix.tasks.jdbc_ingest:run
    parameters: {connection: bankdb, tables: [...]}
  - key: enrich
    type: python
    depends_on: [ingest_core]
    entrypoint: bank.enrich:accounts          # src/bank/enrich.py
    parameters: {run_date: "${params.run_date}", min_balance: 1000}
    retries: 2
    timeout_seconds: 1800
  - key: build_silver
    type: pipeline
    depends_on: [enrich]
    pipeline: silver_accounts
    parameters: {run_date: "${params.run_date}", rows: "${tasks.enrich.output.rows}"}
```

### The code contract (unchanged)

```python
# src/bank/enrich.py
def accounts(run_date: date, min_balance: int = 0, ctx=None) -> dict:
    """Flag accounts above a balance for the run date."""
    ctx.log(f"enriching {run_date}")
    crm = ctx.connection("crm")              # secrets come from Ingestion connections
    spark = runtime.spark_session()          # writes Delta through Spark (principle 1)
    ...
    return {"rows": 1234}                    # the step's output
```

Arguments arrive as keyword arguments; `ctx` is optional (`log`, `connection`, `start_date`,
`run_id`, `workspace`); the returned dict is the step's output, which later steps reference.

## 4. Server

### The flow spec

A flow has its own spec, `FlowSpec` in [`flows.py`](../products/ingestiq/server/prooflix/flows.py). An Ingest tables step is checked by the job form's own rules (`JobSpec`), so a step and a job accept the same tables.

**Built differently from the first proposal:** flows have their own routes (`/api/ingestion/flows`), not `method: "flow"` on `/api/ingestion/jobs`. The job routes assume one task per job (its date ranges, Reset, connection and bronze tables), so a flow there would have needed a special case in each of them. A flow's file starts with its own first line (`FLOW_MARK`), so even a one-step flow is never read as a job.

```python
class IngestStep(_Step):    kind: "ingest";   method, connection, start_date, tables  # checked by JobSpec
class CodeStep(_Step):      kind: "code";     entrypoint, arguments
class PipelineStep(_Step):  kind: "pipeline"; pipeline, parameters
# _Step: key, description, after (None: the step before; []: none), retries, timeout_seconds

class FlowSpec(BaseModel):
    name: str | None
    description: str | None
    parameters: dict[str, Any]     # declared like a pipeline's
    schedule: JobSchedule | None
    steps: list[Step]              # 1 to 50; after names only earlier steps; one writer per bronze table
```

`render` in `flows.py` turns each step into its task and `after` into `depends_on`; `flow_of` reads a flow back
from its file. Saving (`PUT /api/ingestion/flows/{id}`) checks what only the server knows: the connections and
their types, that each code step's function is in the project's `src/` (as the catalog lists it), and that no
job or flow already writes the same bronze tables. The workspace's own validation then checks the rest
(pipelines called and their parameters, references, cycles). Flows run with `POST /api/ingestion/flows/{id}/runs`
and have their own **Flow** card in `GET /api/ingestion/methods`.

### The step catalog

`GET /api/ingestion/step-catalog` returns what the editor's pickers show:

- **Workspace functions**: every top-level function in each project's `src/`, read with
  Python's `ast` module and **never imported**, as [`object_functions.py`](../products/ingestiq/server/prooflix/object_functions.py)
  already does for object functions. For each: the entrypoint, the docstring, and the
  arguments with their type hints and defaults (`ctx` left out). Hints map to form fields:
  `str`, `int`, `float`, `bool`, `date`, `list`, `dict`; anything else is free text.
  Platform tasks and code outside `src/` are left out, matching what the engine accepts.
- **Output keys** can't be known before code runs, so the catalog suggests the keys of the
  function's **last successful run** in any pipeline; otherwise the user types the key.
- **Pipelines**: each with its declared parameters (type, required, default, choices,
  description), excluding the flow itself and pipelines that call it (no cycles).

The route goes in `TAB_PATHS` for the Ingestion tab (principle 8), with tests with sign-in on
and off (principle 23).

## 5. GUI

### The Flow method card

The Ingestion tab gets a **Flow** card next to Database, CDC, Kafka and the others, with the
same stats (last run, next scheduled run). Opening it lists the flows and **New flow**.

### The flow editor

Built from `@prooflix/ui` (principle 25):

![The flow editor](images/ingestion-flows/flow-editor.svg)

- **Header**: the flow's name, its parameters (added and typed like a pipeline's), and its
  schedule (the same control as other jobs).
- **Steps**: an ordered list of cards. Drag to reorder; each step runs after the previous one.
  An advanced **Runs after** box picks several earlier steps, so steps can run in parallel.
  Each card has retries and a timeout.
- **Add step** opens a menu with the three step types; each opens its panel on the side.
- **Graph**: the existing `pipeline-graph.tsx` draws the flow as it is edited. **View YAML**
  shows the generated file read-only (`yaml-editor.tsx`).

### Step panels

- **Ingest tables**: the existing method forms (connection, tables, watermark, keys), reused.
- **Run workspace code**: a searchable function picker grouped by project and module, with
  each function's docstring. Picking one builds a form from its arguments (type, default,
  required when there is no default). **View code** opens the function in `task-code-view.tsx`;
  **Edit in Workspace** links to the Workspace tab. Code is edited there only, because changing
  code is an admin-level power (principle 14).
- **Run pipeline**: a pipeline picker, then a form generated from its declared parameters,
  with the logic of `run-pipeline-form.tsx`.

![The workspace-code step: the form comes from the function's arguments](images/ingestion-flows/code-step.svg)

### References between steps

Every value field has a `{x}` button listing the flow's parameters and the outputs of the
steps it runs after. Choosing one writes `${params.…}` or `${tasks.<step>.output.…}`; the field
shows it as a chip (`{enrich.rows}`). Nobody types the syntax by hand.

![Values passed from step to step, and what Save writes](images/ingestion-flows/references.svg)

### Validate, run, follow

- **Validate** calls the existing `/api/pipelines/{id}/validate` and shows each error on its
  step card.
- **Run** opens the run form for the flow's parameters (`run-pipeline-form.tsx`).
- Runs use the existing screens: `run-tree-view.tsx` (a pipeline step is a child run) and
  `task-run-panel.tsx` for each step's log (`ctx.log` and `print`).

![A flow's run: steps, the child run, and a step's log and output](images/ingestion-flows/run-view.svg)

## 6. Principles that apply

- **4, generated files**: the YAML says it is managed by the Ingestion tab and is not edited by
  hand.
- **1, Spark executes**: workspace code writes tables through the workspace's Spark session.
- **6, secrets**: code reads credentials with `ctx.connection(name)`; none are in the YAML.
- **14, code execution**: steps call only functions in `src/` or platform tasks; the catalog
  reads code with `ast` and never imports it.
- **15, idempotent**: a code step that writes tables replaces or merges its date range, so a
  re-run or a retry never duplicates rows.

## 7. Limits

- Workspace code runs **inside the server process**, in a worker thread, as `python` tasks do
  today. A heavy step uses the server's CPU and memory; heavy data work belongs in Spark.
- Steps have no conditions yet: every step runs when the steps before it succeed.

## 8. Phases

1. **Server** (built): `FlowSpec`, the generator and `flow_of`, the flow routes, the step catalog (the
   `ast` reader, output suggestions, pipeline parameters), the Flow card's stats, tests; `docs/server.md`
   and `docs/pipelines.md`.
2. **GUI**: the Flow card, the editor, the three step panels, the `{x}` reference picker and
   the graph; `docs/client.md`.
3. **Later, if needed**: conditional steps (`run only if rows > 0`) and continue-on-failure.
   Both need small changes in the engine.
