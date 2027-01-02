# Distributed storage and compute: design

Status: **phase 1 is built (section 14 has what was measured); the later phases are proposed**. This document describes how Prooflix moves from one machine to
many: the data lake on shared storage (a shared folder on premises, or a storage account at Amazon, Microsoft or Google), pipelines and large queries on Spark across a Kubernetes
cluster, running on premises and
able to grow past 100 TB. It starts small, with the data we have now.

Facts about other products (Delta Lake, Spark, Unity Catalog, DuckDB, Trino, Ceph, Ozone) were read from their
documentation in December 2026 and are linked where they decide something. What still has to be
proved by a test is listed in [phase 0](#14-phases).

## 1. Goals

1. A pipeline's work is spread over many machines, and adding machines adds capacity.
2. Large SQL queries run the same way; small ones stay as fast as they are now.
3. Tables of 100 TB and more can be stored, loaded incrementally, queried and maintained.
4. Compute is shared: a run takes free capacity when it needs it and gives it back, within the machines you own.
5. One laptop still runs everything: today's local mode stays, and stays the default.

**Not goals:** several active Prooflix servers, sub-second queries over the full lake, a second table
format, and replacing the pipeline engine.

## 2. What ties Prooflix to one machine

| Area | Today | Why it doesn't scale |
|---|---|---|
| Storage | `lakehouse` is a `Path`; tables are created with `mkdir`, found with `is_dir()` (`infra/config.py`, `runtime/catalog.py`, `infra/materialization.py`) | Another machine can't see the folder, and an `s3a://` address doesn't survive `Path` |
| Pipelines | Python tasks run in threads of the server process and share one Spark session, `local[*]` (`engine/runners.py`, `runtime/spark_session.py`) | CPU and memory are one pod's; one heavy task slows every run and the API |
| Queries | Each request opens DuckDB with a view for **every** table, after walking the folders and replaying each Delta log in Python (`api/sql.py`, `delta_log.py`) | One machine, and the preparation grows with the number of tables and files |
| Cloud files | Downloaded to the server, then read (`tasks/object_ingest.py`) | All bytes pass through one disk |
| Kafka | Consumed in Python, 50,000 messages at a time, then handed to Spark (`tasks/kafka_ingest.py`) | One consumer process, and rows pass through the driver |
| Databases | JDBC without partitions (`tasks/jdbc.py`) | One connection per table |
| Writes | `overwrite` counts the table again after writing; `replace_rows` caches its input and collects a column's values (`infra/materialization.py`) | An extra full read, and driver memory |
| Run state | In memory, mirrored to JSON files; interrupted runs are marked failed at start (`runs/store.py`) | A server restart ends every run |

Setting `PROOFLIX_SPARK_MASTER` to a cluster is therefore not enough.

## 3. Target

```mermaid
flowchart LR
    UI["Web clients"] --> SRV["Prooflix server<br/>API, DAG engine, scheduler"]
    SRV --> PG[("PostgreSQL<br/>runs, object model,<br/>Unity Catalog metadata")]
    SRV -->|"creates a Job per run"| W1
    SRV -->|"keeps one running"| QW
    subgraph compute["Compute namespace"]
        W1["Run worker<br/>(Spark driver)"] --> E1["Executors<br/>0..N pods"]
        QW["Query worker<br/>(Spark driver)"] --> E2["Executors<br/>0..N pods"]
    end
    SRV -->|"small queries: DuckDB"| OBJ
    E1 --> OBJ[("Shared folder or storage account<br/>Delta tables, checkpoints")]
    E2 --> OBJ
    W1 --> UC["Unity Catalog"]
    QW --> UC
    SRV --> UC
```

### Decisions

| # | Decision | Instead of | Why |
|---|---|---|---|
| D1 | Keep Delta Lake, Parquet, Spark and Unity Catalog | Iceberg, another engine | They scale to this size; the data and pipeline code stay |
| D2 | The lake's place is a setting: a shared folder on premises, or a storage account (section 4.1) | One required product | Start with what a site has; the tables are the same in both, so they can move later |
| D3 | One Spark application per **root run**, in its own worker pod | One shared cluster; one application per task | Runs are isolated and sized separately, and start-up is paid once per run, not per task |
| D4 | The server creates workers through the Kubernetes API; Spark runs in client mode in the worker | `spark-submit` from the server; a Spark operator | No extra component to install, and the engine keeps control of the DAG |
| D5 | Large queries also run on Spark | Trino | Trino's Delta connector needs a [Hive metastore or Glue](https://trino.io/docs/current/object-storage/metastores.html), so a second catalog. Reconsider it if phase 5 misses its latency goal |
| D6 | DuckDB stays for small queries, chosen openly | Moving all queries to Spark; silent routing | It is faster on small data, but the SQL dialects differ, so an engine is never swapped unseen |
| D7 | One server replica, but runs survive its restart | Several active servers | With the work outside the server, a restart costs seconds of orchestration only |

## 4. Storage

### 4.1 Addresses

The lake's address decides where it is. One setting, `PROOFLIX_DATA_LAKE` in the System tab, takes all of them, and
`PROOFLIX_LAKEHOUSE` (or `lakehouse` in `conf/spark.yaml`) still overrides it for Spark:

| Storage | Address | Access |
|---|---|---|
| **Shared folder** on premises (NFS and similar) | `/mnt/lake` | Mounted at the **same path** in the server, every worker and every executor (in Kubernetes a `ReadWriteMany` volume), with one user id |
| **Amazon S3** | `s3a://bucket/prefix` | Key or role |
| **Azure** (ADLS Gen2) | `abfss://container@account.dfs.core.windows.net/prefix` | Key or service principal |
| **Google Cloud Storage** | `gs://bucket/prefix` | Service account |
| **S3-compatible, on premises** (Ceph, an appliance) | `s3a://bucket/prefix` and an endpoint | Key |

Settings gets a **Data lake storage** form: the kind, its address, its credentials, and **Test**, which writes, lists, reads and deletes
a small file and checks that a file can't be created twice. The same connection kinds exist already for ingestion (`storage.py`).
A local folder on one machine works as today with `local` compute.

```text
<root>/<catalog>/lakehouse/<schema>/<table>/     Delta tables
<root>/<catalog>/checkpoint/<schema>/<table>/    streaming checkpoints
<root>/_prooflix/events/                         Spark event logs
<root>/_prooflix/results/<query id>/             large query results, deleted after a day
```

The workspace runtime gets one small module, `infra/storage.py`: a `Location` (join, URI, exists,
list, delete), using `Path` for folders and Hadoop's `FileSystem`, which Spark already has, for
the rest. `TableRef.location` becomes a `Location`. These uses of `Path` change with it:

- `tenant_catalog`, `ensure_table` and `run_once` (`infra/streaming.py`, its checkpoints): no `mkdir` on object storage.
- `has_delta_files`: does `_delta_log/` have any object.
- `bronze/ingest.py`: lists source folders, and recognises a stale checkpoint by the Delta **table ID**
  instead of file times, which object storage doesn't keep through a copy.
- `workspace_path`: a relative path resolves under the workspace, the source root or the lake root. An
  absolute path or `..` is still refused.

Every workspace in the bundle has its own copy of these modules, so the change goes into each of them.

### 4.2 Two writers on one table

> **This is the main correctness risk of the design.** When two Spark applications commit to a table at the same moment, the
> storage must let exactly one of them create the commit file. If both succeed, one write is silently lost. Today
> there is one Spark application. With D3 there are many.

| Storage | With Delta's own log store | What we do |
|---|---|---|
| **Shared folder** | **Not safe.** In our trial about 3% of simultaneous commits had two winners | Our log store creates the commit file with a hard link, which the file system refuses if the name exists. In the trial: no double winners |
| **Azure, Google Cloud** | Safe: [documented](https://docs.delta.io/delta-storage/) as fully transactional | Nothing extra |
| **Amazon S3** | Not safe: documented as possible data loss | Our log store uses S3's conditional write, "create only if absent". Not tried yet. Delta's `S3DynamoDBLogStore` is the alternative, but it is marked experimental and needs DynamoDB |
| **S3-compatible** | Not safe | The same log store, if the product supports conditional writes: tested per product and version |

So Prooflix ships one small Java library, `prooflix-delta-storage`, with two log stores built on the same rule: *create, never replace*.
Every writer must use it, including maintenance jobs and tools outside Prooflix.

- **Until a storage kind passes the test in section 14, the server runs at most one worker at a time on it.** A lock in Prooflix
  alone is not accepted as the fix: a paused worker can outlive its lock and still commit.
- **The kind of share matters.** It must support hard links and show new files to every machine quickly. NFS has hard links, but
  caches folder listings; Windows shares (SMB) may not offer them. **Test** checks the first, and the trial on the real share checks both.

### Which storage for how much data

| | Shared folder | Storage account | Own object storage |
|---|---|---|---|
| Good for | Starting; up to a few TB, or more on a strong file server | Any size, where data may leave the site | Large lakes that must stay on site |
| Limit | One file server's speed, whatever the number of executors | The site's internet line, if executors stay on premises | Its own machines and the skill to run them |

**Keep storage and executors close.** With a storage account and executors on premises, every byte read crosses the internet line, and most
providers charge for data leaving them: 1 TB over 1 Gbit/s takes over two hours. For large data in an account, run the Kubernetes cluster at that provider.

For own object storage at 100 TB: **Ceph** is the first candidate (S3, runs on Kubernetes with Rook, LGPL), if its conditional writes
pass the test; its [release notes](https://docs.ceph.com/en/latest/releases/tentacle) mention them. **Apache Ozone** is the second: its
file-system buckets have [atomic renames](https://ozone.apache.org/docs/core-concepts/namespace/buckets/layouts/file-system-optimized), but Unity Catalog and DuckDB would have to work with its
addresses. **MinIO** is not for new installations: its [open-source repository](https://github.com/minio/minio) was archived in April 2026.

### 4.3 Catalog and credentials

- Unity Catalog's metadata moves from its built-in H2 database to
  [PostgreSQL](https://unitycatalog.io/docs/how-to/configure-backend-db/), in a database of its own.
- A shared folder needs no key: access is the volume, mounted read-only in the query worker.
- For a storage account, workers get their key from a Kubernetes Secret in the compute namespace, one storage user per role: run worker,
  query worker, server. Keys are replaced on a schedule, and storage traffic uses TLS. At a cloud provider the cluster's own identity replaces keys.
- The query worker's storage user can only read tables. It can write only under `_prooflix/results/`.
- [Credential vending](https://unitycatalog.io/docs/explanation/credential-vending/) (short-lived credentials
  per table) comes later, when tenants must be isolated from each other at the storage level. It needs
  Unity Catalog's own authorization switched on first: without that, whoever reaches it could ask for credentials.

## 5. Pipelines on many machines

### 5.1 The engine stays, tasks move out

`PipelineExecutor` keeps the DAG, retries, timeouts, parameters and sub-pipelines. Only the `PythonTask` part
of `_dispatch` changes: it calls a **task backend**.

| `PROOFLIX_COMPUTE` | Backend |
|---|---|
| `local` (default) | Today's: a thread in the server, one shared session |
| `kubernetes` | The run's worker |

| Task | Where it runs with `kubernetes` |
|---|---|
| `python`: workspace code and Spark platform tasks | Run worker |
| `prooflix.tasks.fast_search:rebuild` | Server, since it needs the server's indexer and no Spark |
| `shell` | Server, as today |
| `pipeline` | Its tasks run in the root run's worker |

A run whose tasks need no worker never starts one.

### 5.2 The worker

`prooflix worker` is a small program in the compute image. One Kubernetes Job is created per root run,
when its first Python task is ready, and it is kept until the run ends.

```mermaid
sequenceDiagram
    participant S as Server
    participant K as Kubernetes
    participant W as Run worker
    participant X as Executors
    S->>S: package the project's code (hash)
    S->>K: create Job (run token, compute profile)
    K->>W: start pod
    W->>S: register, download the code
    W->>K: start Spark, request executors
    loop until the run ends
        W->>S: next task?
        S-->>W: entrypoint, parameters, attempt
        W->>X: Spark work
        W->>S: log lines, progress, heartbeat
        S-->>W: continue or stop
        W->>S: output or error
    end
    W->>K: executors removed
```

- **Code:** the server packages the project (`src/`, `conf/`, `seeds/`) when the run starts. The whole run uses
  that version, also if someone edits a file meanwhile. Executors get it too, for Python functions.
- **`ctx` keeps its contract:** `log`, `parameters`, `start_date`, `stopping` and `wait` behave the same.
  `connection(name)` asks the server. `ctx.workspace` is the unpacked package, with `source/` and
  `data/` linked to the shared volumes, so workspace code runs unchanged.
- **Connections:** a worker gets only the connections named in its tasks' parameters, or listed under
  `connections:` in the pipeline. They are never in the Job, its environment or the logs.
- **Parallel tasks** of one run share its Spark application, with Spark's FAIR scheduler, as threads do today.
- **Stop:** the heartbeat's answer says stop, `ctx.stopping()` turns true and the Spark jobs are cancelled. If the
  worker hasn't ended after 30 seconds, its Job is deleted. Executors belong to the driver pod, so
  Kubernetes removes them with it.
- **Lost worker:** after 60 seconds without a heartbeat, the server deletes the Job and **waits until its pod is
  gone** before the next attempt, so an old attempt can't write beside a new one. Only the current attempt's token can report.
  A task gets one such replacement on top of its own retries, except when the worker ran out of memory.

### 5.3 Compute profiles

A pipeline says how much it needs by name. Administrators define what the names mean.

```yaml
name: Silver transactions
compute:
  profile: large          # small | medium | large; left out: the default profile
  max_executors: 40       # optional, up to the profile's maximum
tasks: ...
```

| Profile (starting values) | Driver | Executor | Executors |
|---|---|---|---|
| `small` | 1 core, 4 GB | none: Spark runs in the worker | 0 |
| `medium` | 2 cores, 8 GB | 4 cores, 16 GB | 0–10 |
| `large` | 4 cores, 16 GB | 8 cores, 32 GB | 0–50 |

`small` keeps small jobs quick, because they don't wait for executors.

### 5.4 Spark settings

| Setting | Value | Why |
|---|---|---|
| `spark.dynamicAllocation.enabled` and `.shuffleTracking.enabled` | `true` | Executors follow the load; Kubernetes has [no external shuffle service](https://spark.apache.org/docs/4.0.0/running-on-kubernetes.html) |
| `spark.decommission.enabled`, with storage and shuffle block migration | `true` | Work survives a node taken down for maintenance |
| `spark.sql.adaptive.enabled` | `true` | Merges small partitions and splits skewed ones |
| `spark.sql.shuffle.partitions` | By profile, instead of 32 | Adaptive execution merges down from it |
| `spark.kubernetes.driver.pod.name` | The worker's pod | Executors are cleaned up with it |
| `spark.driver.maxResultSize` | 2 GB | A careless `collect()` fails its run, not the server |
| Time zone settings | UTC, as today | Principle 16 |

Executors need fast local disks for shuffles: a large join can write about as much as it reads. Use local NVMe where possible.

### 5.5 Image and cluster

- A second image, `prooflix-spark`, based on the official `apache/spark` image of the pinned version, with the
  `prooflix` package, today's Spark packages, the Kafka source and the storage connectors. The jars are in Spark's own
  folder, so nothing is resolved at start (principle 22). Driver and executors use this same image.
- Spark 4.0 needs Kubernetes 1.30 or later.
- Workers live in a **separate namespace** with a `ResourceQuota`. A worker's service account can manage pods,
  services and config maps there and nothing elsewhere; the server's can manage Jobs there.
- Node groups, by label: one for the server, databases and drivers; one for executors, with local NVMe for shuffles; one for
  storage. Storage and executors don't share machines, so a heavy query can't starve the storage.
- **The number of machines is fixed**, so executors compete for them. Kubernetes priorities decide: the server and
  databases first, then drivers, then scheduled pipelines, then queries. The query worker keeps a small guaranteed share.
- Every image comes from an internal registry, and nothing is downloaded at run time, so a site without internet works.
- `PROOFLIX_MAX_WORKERS` limits simultaneous runs. A run over the limit waits, and its log says so. It is 1 until the share has passed
  `prooflix storage-check`.
- As built, both images come from one Dockerfile and share their layers with Python, Java and Spark. Only Spark's entrypoint scripts come from the
  official image, whose Python (3.10) is older than Prooflix's.

## 6. Parallel ingestion

Principle 15 holds throughout: running a job again never duplicates rows.

| Source | Change | What limits it afterwards |
|---|---|---|
| **Cloud files** | Executors read the objects directly. Files already read are found with a join against a small ledger table, not collected to the driver | Storage throughput |
| **Kafka** | Spark's Kafka source, as a batch between two sets of offsets. The start still comes from the offsets stored in bronze, so today's exactly-once rule stays | The topic's partitions |
| **Databases** | Split by a numeric or date column into ranges, one connection each. The job sets the column and the number of connections (default 1, as today) | The source database |
| **CDC** | One reader per log, since the order matters. Batches go to storage first, then merge into several tables in parallel | The log's single reader |

- The JDBC reader must use `dbtable` with a subquery instead of `query`, which Spark doesn't allow with partitions.
- The highest watermark in bronze should come from Delta's file statistics, not from reading the column.
- The credentials of a source bucket are set for that bucket only, in that run's Spark session.
- Each connection gets a limit on parallel reads across all jobs, so scaling out can't overload a customer's database.

## 7. Tables at 100 TB

The cheapest byte is the one not read. At this size, layout matters as much as machines.

- **Incremental by default.** Silver and gold process new or changed rows. A full rebuild of a table over 1 TB needs
  an explicit parameter.
- **Clustering.** Large tables use [liquid clustering](https://docs.delta.io/delta-clustering/) on up to four columns that
  queries filter by, such as the date and the customer. It can be added to an existing table;
  old data is rearranged only by `OPTIMIZE ... FULL`. It can't be combined with partitions.
- **File size.** Aim for 256 MB to 1 GB. At 512 MB, 100 TB is about 200,000 files. At 1 MB it would be
  100 million, which no engine handles well.
- **Maintenance.** A new platform task, `prooflix.tasks.table_maintenance:run`, runs `OPTIMIZE` and `VACUUM` on a
  schedule. Old files are kept for 7 days, which must be longer than the longest query or run.
- **Writes.** `overwrite` takes its row count from the commit's metrics. `replace_rows` stops caching its input and
  collecting values: the file ledger already says which files are new.
- **Deletion vectors and column mapping stay off** until DuckDB reads through its own Delta support (section 9.1), because
  `delta_log.py` can't read such tables.

### What to expect

These are estimates, assuming 100 MB/s read per core **and storage and network that keep up** (section 8 has what that takes).
Phase 0 replaces the assumption with a measurement.

| Work | Read | Cores | Reading time |
|---|---|---|---|
| Filtered query on a clustered table (1% read) | 1 TB | 100 | about 2 minutes |
| Daily increment | 1 TB | 100 | about 2 minutes |
| Full scan | 100 TB | 500 | about 35 minutes |
| Full scan | 100 TB | 1,000 | about 17 minutes |

Joins, sorts and writes add to this, often several times over.

## 8. Hardware on premises at 100 TB

Not needed to start: phases 1 and 2 run on machines you have. This is for own object storage at full size.

Starting points for a quotation, not a final size. They assume 100 TB of Delta data, about 1 TB arriving a day and about 20
people querying.

### Storage capacity

| | Copies on 3 nodes | Erasure coding 6+3 |
|---|---|---|
| 100 TB of data | 300 TB | 150 TB |
| With 30% for old versions and compaction | 390 TB | 195 TB |
| Raw disk to buy, filled to 75% | **520 TB** | **260 TB** |
| Storage nodes | 3 or more | 10 or more: 9 hold each block, one spare to repair onto |

Erasure coding is the better choice at this size. Growth comes on top: 1 TB a day kept for a year adds 365 TB of data, so
**how long bronze is kept matters more than today's 100 TB**.

### Throughput

Cores aren't the first limit on premises. 500 cores at 100 MB/s need 50 GB/s from the storage, which is 400 Gbit/s of network.

| Storage network (10 nodes) | At most | Full scan of 100 TB | Cores it can feed |
|---|---|---|---|
| 10 Gbit/s each | 12.5 GB/s | about 2 h 15 min | 125 |
| 25 Gbit/s each | 31 GB/s | about 55 min | 310 |
| 100 Gbit/s each | 125 GB/s | about 15 min | 1,250 |

The disks must keep up as well: a hard disk reads roughly 150–200 MB/s, so 31 GB/s takes around 200 of them. Use NVMe for data
that is queried often.

### First cluster

| Role | Machines | Each |
|---|---|---|
| Server, databases, drivers | 3 | 32 cores, 128 GB, mirrored SSD |
| Executors | 4, then add as measured | 64 cores, 384 GB, 2 × 4 TB NVMe for shuffles, 25 Gbit/s or more |
| Storage | 10 | About 30 TB raw, 25 Gbit/s or more |

This gives about 250 executor cores, within what 25 Gbit/s storage can feed. For the trials, three to five existing machines are enough.

### Operations

- **Backups:** PostgreSQL (runs, object model, Unity Catalog) every day, restored as a test. Erasure coding protects against
  broken disks, not against deletion or the loss of the site.
- **A second site,** if you need one: copy gold and the source data at least; the rest can be rebuilt. The time that takes must be measured.
- **Failures to rehearse:** one storage node, one executor node, and the node with the server.

## 9. Queries

### 9.1 Small queries: DuckDB

- Tables come from **Unity Catalog's API**, not from walking folders. Local folders keep today's way.
- Only the tables a query names are opened. Schemas and file lists are cached by Delta version.
- A shared folder is read as today, through `delta_log.py`. A storage account is read through DuckDB's own [Delta extension](https://duckdb.org/docs/2.0/core_extensions/delta.html), which also
  reads deletion vectors and column mapping. The extension ships in the image.
- The sandbox stays: read-only, a single `SELECT`, no other paths. Today it relies on switching off external access, so
  phase 0 has to prove an equally strict setting for object storage. If there is none, DuckDB runs in a
  separate process with read-only credentials for the lake.

### 9.2 Large queries: the query worker

A long-running worker, the same program with one more kind of work: SQL. It has its own executors, from zero to a
limit, so queries and pipelines don't compete for them.

We don't expose Spark Connect or the Thrift server. [Spark Connect has no built-in
authentication](https://spark.apache.org/docs/latest/spark-connect-overview.html), and the worker's
channel to the server already exists.

| Route | Does |
|---|---|
| `POST /api/sql/queries` | Starts a query, answers `202` with its id |
| `GET /api/sql/queries/{id}` | Status, progress, bytes read, and the rows when ready |
| `DELETE /api/sql/queries/{id}` | Stops it |

`POST /api/sql/query` stays for DuckDB.

**Choosing the engine.** The SQL Editor has a choice, **Fast** (DuckDB) or **Distributed** (Spark), kept per tab. When a
query's tables are together larger than `PROOFLIX_SQL_LOCAL_MAX_GB` (default 50), Fast refuses it, says why
and offers Distributed. The text isn't translated between dialects.

**Limits, each a system parameter:** running time (default 30 minutes), bytes read per query, queries per user (3) and in
total (20), and rows returned to the browser. Bigger results are written to storage and downloaded.

**Safety.** Spark SQL can do more than read tables, so one check isn't enough:

- the analysed plan must be a query, not a command;
- reading files by path is off (`spark.sql.runSQLOnFiles=false`);
- functions that call Java (`reflect`, `java_method` and their variants) are refused;
- the worker's storage identity can only read, whatever the SQL says.

### 9.3 InsightIQ and other readers

- **Object lists and lookups** stay on DuckDB for types within the size limit. Larger types need Fast search (OpenSearch) or a
  prepared gold table, and publishing one without either gives a warning.
- **Index builds** read through DuckDB today. A type above the limit needs a Spark-built index: see [object-model-scale-design.md](object-model-scale-design.md).
- **Catalog export** refuses a table above the limit and points to Exports, which run on Spark.
- **Drop schema** deletes by storage prefix, after the same confirmation.

## 10. Run state

`RunStore` gets a PostgreSQL implementation with the same methods. Existing JSON history is imported once.
Logs are appended in batches to their own table, not rewritten with the run each time.

After a restart, with `kubernetes`:

1. The server loads unfinished runs and lists the worker Jobs.
2. Workers keep working and buffer their logs until the server answers again.
3. A run whose worker is alive is **reattached**. One without a worker follows today's rule: marked failed, and started again once.

This needs the engine to rebuild a run's DAG position from its stored task states, so it is a phase of its own. Until then, a
server restart stops the workers and the scheduler resumes the runs as it does today.

A second, standby server needs the workspaces and `PROOFLIX_HOME` off the single-node volume. That is left for later.

## 11. Security

| Principle | What this design does |
|---|---|
| 6, 9: secrets, least privilege | Separate identities for the server, run workers and query worker. Workers never see `PROOFLIX_HOME` |
| 8: the server enforces access | Worker routes are under `/api/worker/`, accept only a run's token and never a user session. A token is random, stored hashed, valid for one worker and dies with it; the one in the Job works once, to register |
| 9: internal services not exposed | Network policies: workers reach the server, Unity Catalog, storage and the sources, and nothing else on the internet; nothing outside the namespace reaches workers. Spark's own traffic is authenticated and encrypted |
| 14: code execution is an admin power | The same entrypoint checks, made by the server **and** by the worker. Workspace code leaves the server process, which is safer than today |
| 21: free dependencies | Spark, the storage connectors and the Kafka source are open source; `licences/collect.py` covers the new image too |

With one worker identity, workspace code can reach every tenant's tables, as it can today. Isolation between tenants needs credential vending (section 4.3).

Principles to change when this is built: **3** (Spark also reads for large queries; tables may be in a storage account), **14** and
**22** (two images), and a new one: *in distributed mode, no task code runs in the server process*, with shell tasks as the
named exception.

## 12. Configuration and screens

| System parameter | Default | Meaning |
|---|---|---|
| `PROOFLIX_COMPUTE` | `local` | `local` or `kubernetes` |
| `PROOFLIX_COMPUTE_NAMESPACE` | – | Where workers are created |
| `PROOFLIX_COMPUTE_IMAGE` | Set by the chart | The `prooflix-spark` image |
| `PROOFLIX_COMPUTE_CONFIG` | Set by the chart | JSON file with the profiles, volumes and service accounts |
| `PROOFLIX_MAX_WORKERS` | `1` | Runs with a worker at the same time; raise it when the share passed the check |
| `PROOFLIX_SQL_LOCAL_MAX_GB` | `50` | Largest input for the Fast engine |
| `PROOFLIX_SQL_TIMEOUT_MINUTES` | `30` | Longest Distributed query |

Compute profiles are Helm values (`compute.profiles`). `kubernetes` with a lake in a folder needs
the shared volume in the chart (`dataLake.volume`, `ReadWriteMany`); without it the server refuses to start and says what to set.

| Screen | Change |
|---|---|
| Pipelines, Ingestion | Choose a compute profile; for databases, the split column and connections |
| Runs | "Waiting for compute", executors in use, Spark stage progress, a readable reason when a worker runs out of memory |
| SQL Editor | Fast or Distributed, progress, Stop, bytes read |
| Catalog | Size, file count, clustering, last maintenance |
| Monitoring | Workers and executors by run |

Spark event logs go to storage. A Spark history server is an optional part of the chart.

## 13. Moving an existing installation

The Parquet files and the table format don't change. Tables are copied, not converted.

1. Pause schedules and wait for runs to end.
2. Copy each table's folder, with `_delta_log`, to its new address.
3. Copy the checkpoints of table streams (silver, gold). Delta's table ID is in the copied log, so they should still match; test it.
4. Register the new addresses in Unity Catalog, in the new PostgreSQL-backed one.
5. Compare row counts, key totals and Delta versions, old against new.
6. Switch `PROOFLIX_LAKEHOUSE`, run one pipeline, then turn the schedules on.
7. Keep the old folder, unchanged, until the new one has been accepted.

**Going back:** before step 6, nothing has changed. Afterwards, rows written to the new lake aren't in the old one, so going back
means running the ingestion for those days again.

> **If the source files move too,** bronze would read them all again. Its checkpoints and the `_source_file` column hold full file
> addresses, so moved files look new and wouldn't replace their earlier rows. Before the move, `_source_file` matching
> must compare the path relative to the source root. New bronze checkpoints then start with files changed after the switch.

## 14. Phases

Each phase is usable alone and ends with a test that can fail.

| Phase | Builds | Done when |
|---|---|---|
| **0. Trials** | Nothing permanent; answers the questions below | Each question has a measured answer, written here |
| **1. Distributed pipelines, on a shared folder** | The folder log store, worker, compute image, profiles, Helm, Runs screen | The bundle's bronze, silver and gold run on today's data with the same rows as in local mode, and at least 2.5 times faster with 4 times the executors; killing an executor doesn't fail the run; killing the driver causes one clean retry and no duplicate rows |
| **2. Storage accounts** | `Location`, the S3 log store, the Data lake storage form, Unity Catalog on PostgreSQL, the DuckDB reader, migration tool | The same pipelines give the same rows on a folder, S3, Azure and Google Cloud; Catalog and SQL Editor work on all of them |
| **3. Parallel ingestion** | The four sources of section 6 | Throughput grows with executors up to the source's limit; every job run twice gives the same rows |
| **4. Tables at scale** | Clustering, maintenance, incremental writes | A filtered query on 10 TB reads under 5% of the table |
| **5. Distributed queries** | Query worker, routes, editor | 20 simultaneous queries on 10 TB finish or are stopped by a limit, and the server's API stays responsive |
| **6. Durable runs** | Runs in PostgreSQL, reattaching | Restarting the server during a run loses neither the run nor its logs |

Phase 1 comes first because a shared folder needs the fewest changes: today's addresses, catalog and SQL Editor keep working. Phases 3, 4
and 5 can change order.

**Scale tests:** today's data (about 60 GB) in phases 1 and 2, then 1 TB in phase 3, 10 TB in phases 4 and 5, and 100 TB last, on the machines you will use. Data comes from a
generator pipeline in `prooflix-assets-bundle`. A laptop with kind can prove that it works, not how fast it is.

### First trial: results

Run on 29 December 2026 on one Mac, with Spark 4.0.5 and Delta 4.3.1. A Spark cluster of one master and four worker processes (2 cores and
5 GB each) read a copy of the `tenant1-high` lake. The live data was not touched.

**Queries on `silver.transactions`: 398,057,504 rows, 10 GB**

| Executors | Read and hash every column | Group by 113 million accounts |
|---|---|---|
| 1 (two runs) | 33 s, 31 s | 31 s, 29 s |
| 2 | 17 s | 17 s |
| 4 | 10.5 s | 10 s |

Every run gave the same rows and the same hash. Four executors were about 3 times faster than one.

**Losing an executor.** A pipeline grouped the same table and wrote a new Delta table. One of its four executors was killed 9 seconds in.
Spark reported the loss and repeated its tasks, and the result was exact: 112,940,826 accounts, 398,057,504 rows.

**Several writers.** Four processes tried to create the same commit file at the same moment, 2,000 times:

| Log store | Exactly one winner | Two or more winners |
|---|---|---|
| Delta's `HDFSLogStore`, used for folders (two runs) | 1,944 and 1,941 | **56 and 59** |
| The trial's hard-link log store (two runs) | 2,000 and 2,000 | 0 and 0 |

A gentler test, 8 Spark applications making 25 commits each to one table, lost nothing with either log store. So the fault is rare in
normal use, which also means that nobody would notice it.

**What this doesn't show:** a network between the machines, a real shared folder (this was one Mac's disk), Kubernetes, Unity Catalog with
several applications, or any storage account.

### Phase 1 on Kubernetes: results

Run on 29 December 2026 on one Mac: a kind cluster with two nodes, an NFS 4.1 server, a Unity Catalog and the chart of this repository. The data was
a copy of `tenant1-low` (23.5 million bronze rows). A run had two executors.

| Phase 1 is done when | Result |
|---|---|
| Same rows as in local mode | **Yes.** All 12 tables: same row count and same hash of every column but `_source_file` and `_ingested_at` |
| Killing an executor doesn't fail the run | **Yes.** Same 12 tables, no task retried |
| Killing the driver: one clean retry, no duplicates | **Yes.** One new worker, which skipped the finished tables; same 12 tables |
| The new worker on another machine | **Bronze and silver only,** 11 tables the same. The trial's lake was removed before gold ended |
| 2.5 times faster with 4 times the executors | **Not shown.** See below |

Two nodes that raced for 1,000 commit files on the NFS share: exactly one winner for each.

**Speed.** With one executor the whole flow took 107 s and 102 s. Docker had 8 GB, shared with other services, so four executors ran it out of memory,
and later two of the final size did too. The one complete run with two executors that lost none took 100 s, with other mount options and smaller
executors, so it can't be compared fairly. The first trial's 3 times faster (above) was Spark without Kubernetes. This needs a cluster with about 40 GB free and
more data: with so little, starting and committing take much of the time.

**What the trial changed**

- Executors get the project's files too, at the worker's path: silver reads its seeds on them.
- NFS is mounted with `acdirmin=0,acdirmax=0,lookupcache=pos`. With NFS's defaults, one node saw the other's new files about 30 seconds late.
- At least 640 MiB of an executor stays outside Java's heap. With 384, Kubernetes killed executors that wrote Parquet. This larger size was tried with one executor only.
- The end of a lost worker's own output goes to the run's log.

**Row counts.** In the trial, bronze printed too many rows after a lost executor (10.9 million for 8.8 million), because Spark counts repeated work in
`numInputRows`. The table was right. The bundle's `infra/streaming.py` now counts the rows written instead.

### Still to answer in phase 0

1. The several-writers tests again, on the **real shared folder** from different machines, and on each storage account. 20 drivers append to
   one table 1,000 times each, while some are killed at random; every row must be there exactly once.
2. Does Unity Catalog 0.7.0 register and serve external tables on S3, Azure and Google Cloud, through its Spark connector, with our own key?
3. Can DuckDB read only the lake in a storage account, with other paths refused?
4. ~~How long does a worker take to start?~~ About 5 seconds until its executors work, with the image already on the node.
5. What are the real read speeds: per core, for the file server, and for a storage account from your site?

## 15. Risks

| Risk | Answer |
|---|---|
| Lost commits on a shared folder or S3 | Section 4.2: our log store, tested on each storage kind; one worker at a time until it passes |
| Storage or network is slower than the cores | Measured in phase 0, before executor machines are bought |
| Running a storage cluster needs its own skills | Named owners and training, a support contract, or an appliance |
| Workspace code that uses local paths, `collect()` or `toPandas()` | A check of `src/` that lists such calls before a workspace is switched to `kubernetes` |
| Skewed data keeps one executor busy | Adaptive execution, clustering, and stage progress that shows it |
| One team uses all the machines | Quotas, priorities, limits per profile and query, bytes and core-hours shown per run |
| Slow start of short, frequent pipelines | The `small` profile. Schedules seconds apart should stay `local` or become continuous |
| More to operate | Local mode stays supported. The team needs Kubernetes and Spark skills |

## 16. Decisions needed

| Question | Assumed here | What it changes |
|---|---|---|
| Where does it run? | **Decided: on premises,** starting with today's data | Phase 1 |
| Where is the lake? | **Decided: a shared folder on premises, or an account at Amazon, Microsoft or Google** | Sections 4.1 and 4.2 |
| Which share is it (NFS, a NAS model, Windows)? | NFS | Whether hard links work |
| Which provider first? | Azure or Google Cloud need no log store of ours; S3 does | Order of work in phase 2 |
| Is there a Kubernetes cluster, version 1.30 or later, and who runs it? | One will be set up | Skills, support, time |
| May the site reach the internet? | Only the storage account, if one is used | An internal image registry is required |
| How long is bronze kept? | 30 days after silver is built, then source files only | Disk to buy: about 365 TB of data per year if everything is kept |
| How much data arrives each day? | About 1 TB | Cluster size, ingestion priorities |
| How many people query at once? | About 20 | Query worker size, and whether Trino is worth its second catalog |
| Must tenants be isolated from each other in storage? | Not at first | Credential vending moves into phase 2 |
| How fast must a large query answer? | Minutes | Seconds would favour Trino or prepared tables |
