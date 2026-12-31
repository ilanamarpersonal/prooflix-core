# Deployment

Prooflix ships as **one container**: the FastAPI server, which also serves the
built React clients on port 8000: the portal at `/` (sign-in, product tiles),
IngestIQ under `/ingestiq/`, InsightIQ under `/insightiq/`, Monitoring under `/monitoring/` and
Settings & Management under `/settings/`. The repository has three layers on top of
each other:

```mermaid
flowchart LR
    DF["Dockerfile<br/>image prooflix:&lt;tag&gt;"] --> HC["Helm chart<br/>deploy/helm/prooflix"]
    HC --> TF["Terraform<br/>deploy/terraform"]
    TF -->|"helm_release"| K8S["Kubernetes<br/>(kind locally)"]
    HC -->|"helm install"| K8S
```

## Image (`products/ingestiq/Dockerfile`)

* **Stage 1** (Node 20) builds the four clients (portal, IngestIQ, InsightIQ, Settings) from the npm
  workspace (with `packages/ui`).
* **Stage 2** (Python 3.12 + uv) installs the server from `uv.lock`, with the
  `spark` extra (PySpark), and copies the client builds next to it.
* **Spark**: Java 17 is copied in from `eclipse-temurin:17-jre` (OpenJDK, GPLv2
  with the Classpath Exception, free for commercial use; `JAVA_HOME=/opt/java/openjdk`).
  The Spark packages pipelines use (Delta Lake 4.3.1, the Unity Catalog connector
  0.7.0, Avro, and the JDBC drivers the Ingestion tab's jobs use: Oracle ojdbc11,
  SQL Server mssql-jdbc, MariaDB Connector/J for MySQL, PostgreSQL; build argument `SPARK_PACKAGES`) are fetched at build time into
  `/opt/spark-ivy` (`PROOFLIX_SPARK_IVY`, `PROOFLIX_SPARK_PACKAGES`), so pods
  start without downloading anything. Rebuild the image now and then for Java
  security updates. The repository layout is kept under `/app`
  (`/app/products/ingestiq/server`, `/app/products/ingestiq/client/dist`,
  `/app/products/portal/client/dist`, `/app/products/insightiq/client/dist`, `/app/products/settings/client/dist`, `/app/products/monitoring/client/dist`), because the server finds the clients
  relative to its product folder.
* **Third-party licences:** each build writes `/app/THIRD-PARTY-LICENSES.txt`, every Python, Java and npm package
  in the image with its licence text (`products/ingestiq/licences/collect.py`); most of these licences ask for it
  when the image is given to others. The build stops at a package whose licence is unknown or not allowed (a GPL
  library), or that has no text: add the text to `licences/texts/<package>.txt`. To read the file:
  `docker run --rm --entrypoint cat prooflix:dev /app/THIRD-PARTY-LICENSES.txt`.
* **`--target spark`** builds the second image, `prooflix-spark`, for the workers and Spark executors of distributed runs. It shares
  the layers with Python, Java and Spark, and adds the log store of shared folders (`products/ingestiq/spark/delta-storage`).
* Runs as a non-root user (uid 10001) with
  `prooflix serve --host 0.0.0.0 --port 8000`.
* Data lives under `/data`: `PROOFLIX_WORKSPACES=/data/workspaces`,
  `PROOFLIX_CATALOG=/data/catalog` and `PROOFLIX_HOME=/data/.prooflix` (the
  workspace list and the active workspace). The data lake defaults to each
  workspace's `data/` on that volume; `dataLake` moves it (see below).

## Helm chart (`deploy/helm/prooflix`)

```mermaid
flowchart TB
    SVC["Service (ClusterIP :8000)"] --> POD
    ING["Ingress (optional, off)"] --> SVC
    subgraph DEP["Deployment: replicas 1, strategy Recreate"]
        POD["Pod: prooflix<br/>probes on /api/health"]
    end
    POD --> PVC["PersistentVolumeClaim<br/>mounted at /data<br/>kept on helm uninstall"]
```

| Choice | Why |
|---|---|
| Exactly one replica, `Recreate` | Run history is held in memory and the scheduler runs in the server process; two pods would run every schedule twice. The volume is `ReadWriteOnce`. |
| Persistent volume at `/data` | Workspaces (pipelines, code, run history), the catalog and the active choice survive restarts. The claim has `helm.sh/resource-policy: keep`. |
| Startup, liveness and readiness probes on `/api/health` | The pod only gets traffic once the server answers. |
| `terminationGracePeriodSeconds: 60` | Running tasks get time to finish their current step on shutdown. |
| A read-only service account for Monitoring (`monitoring.enabled`, default on) | Monitoring reads node and pod usage (`metrics.k8s.io`, from metrics-server), node capacity and pod limits: a ClusterRole with `get` and `list` on `nodes` and `pods` in the core and metrics API groups, nothing else. Off: the pod mounts no Kubernetes token at all and Monitoring says it isn't configured. |
| metrics-server included (`metricsServer.enabled`, default `auto`) | Monitoring reads usage from it and a cluster can have only one: the chart installs it when the cluster has none, keeps the one it installed, and leaves another's alone (AKS and GKE bring their own). `auto` asks the cluster, so with tools that only render the chart (`helm template`, Argo CD) set `true` or `false`. `metricsServer.kubeletInsecureTls` skips the check of the nodes' certificates: `auto` does so only on kind; other clusters with self-signed kubelet certificates (kubeadm's default) need `true`, or `helm install --wait` ends in a timeout because metrics-server never gets ready. |
| Ingress off by default | Keep it internal: some tabs run code on the server; reach it with `kubectl port-forward` or an internal Ingress. |

Main values: `image.repository/tag/pullPolicy`, `prooflix.scheduler`,
`prooflix.maxDepth`, `prooflix.startDate`, `prooflix.extraEnv`,
`persistence.size/storageClass/existingClaim`, `sourceData.*`, `dataLake.*`,
`ingress.*`, `resources`, `metricsServer.*`, `monitoring.enabled`, `monitoring.prometheus.*` (`url`, `user`, `existingSecret` with key
`password` or `token`: Monitoring reads Prometheus instead of metrics-server).

**System parameters in the pod.** The chart sets these environment variables;
the rest keep their defaults (see [server.md](server.md#configuration)):

| Variable | Set from |
|---|---|
| `PROOFLIX_WORKSPACES` | `/data/workspaces` (fixed) |
| `PROOFLIX_CATALOG` | `/data/catalog` (fixed) |
| `PROOFLIX_HOME` | `/data/.prooflix` (fixed, on the volume) |
| `PROOFLIX_SCHEDULER` | `prooflix.scheduler` |
| `PROOFLIX_AUTH` | on (set `prooflix.extraEnv` to turn it off; deliberately not a value) |
| `FORWARDED_ALLOW_IPS` | `ingress.forwardedAllowIps` (default `*`) when the Ingress is on, so the session cookie is `Secure` behind TLS |
| `PROOFLIX_MAX_DEPTH` | `prooflix.maxDepth` |
| `PROOFLIX_START_DATE` | `prooflix.startDate`, when not empty |
| `PROOFLIX_SOURCE_DATA` | `sourceData.path`, or its volume's mount path |
| `PROOFLIX_DATA_LAKE` | `dataLake.path`, or its volume's mount path |
| `PROOFLIX_PROMETHEUS_URL` / `_USER` / `_PASSWORD` / `_TOKEN` | `monitoring.prometheus.url` / `.user`, and keys `password` / `token` of `.existingSecret`, when `url` is set |

A value edited in the **System** tab is saved in `PROOFLIX_HOME` on the volume
and wins over the chart's value, so it survives pod restarts and upgrades;
remove it in the System tab to go back to the chart's value. **Restart server**
applies edits without restarting the pod (`PROOFLIX_CORS` needs a
`kubectl rollout restart`).

**Source data** (`sourceData`): the raw files pipelines read. Every workspace's
`source/` becomes a link to it (`PROOFLIX_SOURCE_DATA`). Same keys as `dataLake`
below (mounted at `/source-data`), plus `sourceData.volume.readOnly` (default
`true`: Prooflix never writes there). Terraform: `source_data_*` variables.

**Data lake** (`dataLake`): what pipelines build, `data/<catalog>/<schema>/<table>/`
(bronze, gold) and their checkpoints; the catalog and the SQL editor read it.
Every workspace's `data/` becomes a link to it (`PROOFLIX_DATA_LAKE`). A
workspace can still choose its own folders in the web client.

| Value | Default | Meaning |
|---|---|---|
| `dataLake.path` | `""` | Folder in the pod. Empty: `dataLake.volume.mountPath` when the volume is enabled, else each workspace's own `data/` |
| `dataLake.volume.enabled` | `false` | Mount a separate volume for the data lake (data lakes outgrow the main volume) |
| `dataLake.volume.mountPath` | `/datalake` | Where it is mounted |
| `dataLake.volume.size` / `storageClass` / `accessModes` | `100Gi` / cluster default / `ReadWriteOnce` | For the PVC the chart creates (kept on `helm uninstall`) |
| `dataLake.volume.existingClaim` | `""` | Mount a PVC you created, e.g. one bound to existing data |

For example `helm install prooflix deploy/helm/prooflix --set sourceData.volume.enabled=true --set sourceData.volume.existingClaim=raw-files --set dataLake.volume.enabled=true --set dataLake.volume.size=500Gi`.
Terraform has matching `data_lake_*` variables.

**Spark and Unity Catalog.** Spark is the execution engine inside pipeline
tasks; Prooflix still orchestrates. Tasks share one Spark session in local mode
inside the Prooflix pod, so the pod's memory limit has to cover the Spark driver.
The chart also runs the open-source Unity Catalog server, where the Delta tables
are registered (`tenant1.bronze.*`, `tenant1.silver.*`, `tenant1.gold.*`); their
files stay in the data lake folder.

```mermaid
flowchart LR
    subgraph POD["Prooflix pod"]
        SRV["server: orchestrates pipelines"] --> SP["Spark (local mode)<br/>Delta, Avro"]
    end
    SP -->|"table names, schemas"| UC["Unity Catalog pod<br/>Service :8080"]
    UC --> UCPVC["PVC: UC metadata"]
    SP -->|"Delta files"| DL["data lake volume"]
```

| Value | Default | Meaning |
|---|---|---|
| `spark.master` | `local[*]` | `PROOFLIX_SPARK_MASTER` |
| `spark.driverMemory` | `4g` | `PROOFLIX_SPARK_DRIVER_MEMORY`; keep it below `resources.limits.memory` (default `6Gi`) |
| `spark.conf` | `{}` | More Spark settings (`PROOFLIX_SPARK_CONF`, JSON) |
| `unityCatalog.enabled` | `true` | Run the Unity Catalog server (`unitycatalog/unitycatalog:v0.7.0`) in the release |
| `unityCatalog.uri` | `""` | Use a Unity Catalog server elsewhere instead (`PROOFLIX_UC_URI`; default: this release's) |
| `unityCatalog.token` | `""` | `PROOFLIX_UC_TOKEN`, when that server needs one |
| `unityCatalog.catalog` | `tenant1` | The tenant catalog (`PROOFLIX_UC_CATALOG`) |
| `unityCatalog.persistence.*` | `1Gi` volume | The server's metadata database (kept on `helm uninstall`) |

Terraform: `spark_driver_memory`, `unity_catalog_enabled`, `unity_catalog_uri`,
`unity_catalog_catalog`.

**PostgreSQL.** The chart runs PostgreSQL (`postgres:16.4-alpine`, PostgreSQL License) as a
StatefulSet with its own volume, for InsightIQ's object model: versions of published types, the
edits actions make, and the audit log. The server gets `PROOFLIX_DATABASE_URL`, `_USER` and
`_PASSWORD`; the password is generated on the first install and kept in the Secret
`<release>-postgres` (key `password`), or comes from `postgres.auth.existingSecret`. It is only
reachable inside the cluster (`kubectl port-forward svc/<release>-postgres 5432` to look inside).

| Value | Default | Meaning |
|---|---|---|
| `postgres.enabled` | `true` | Run PostgreSQL in the release |
| `postgres.auth.user` / `database` / `password` | `prooflix` / `prooflix` / generated | Its user and database |
| `postgres.externalUrl` | `""` | With `enabled: false`: your own database (`postgresql://host:5432/db`), with `auth.user` and `auth.existingSecret` |
| `postgres.persistence.*` | `5Gi` volume | Its data (kept on `helm uninstall`) |

Locally, the `prooflix-postgres` entry of `.claude/launch.json` runs it in Docker (on 127.0.0.1
only, password `prooflix-dev`, data in the `prooflix-postgres-data` volume):

```bash
docker run --rm --name prooflix-postgres -p 127.0.0.1:5432:5432 -e POSTGRES_USER=prooflix \
  -e POSTGRES_PASSWORD=prooflix-dev -e POSTGRES_DB=prooflix -v prooflix-postgres-data:/var/lib/postgresql/data \
  postgres:16.4-alpine
```

then set `PROOFLIX_DATABASE_URL=postgresql://localhost:5432/prooflix`, `_USER=prooflix` and
`_PASSWORD` in the System tab and restart the server.

**OpenSearch.** The chart runs OpenSearch (`opensearchproject/opensearch:2.19.1`, Apache 2.0) as a
one-node StatefulSet with its own volume, for the object model's fast search, and gives the server
`PROOFLIX_SEARCH_URL`. It doesn't create `prooflix-*` indexes on its own (`action.auto_create_index`), so a write to an index deleted by hand fails instead of making a bare one. Its security plugin is off: a NetworkPolicy lets only the Prooflix server
reach it, and its Service is never exposed outside the cluster. The index is a copy, rebuilt from the
lake when needed, so its volume is deleted with the release.

| Value | Default | Meaning |
|---|---|---|
| `opensearch.enabled` | `true` | Run OpenSearch in the release |
| `opensearch.javaOpts` | `-Xms1g -Xmx1g` | Its memory (give it about half of `resources.limits.memory`) |
| `opensearch.externalUrl` | `""` | With `enabled: false`: your own OpenSearch, with `auth.user` and `auth.existingSecret` when its security is on |
| `opensearch.persistence.*` | `20Gi` volume | The indexes (about 150 bytes per object per searchable property; 65 million objects took several GB) |

Locally, the `prooflix-opensearch` entry of `.claude/launch.json` runs it in Docker (127.0.0.1 only,
1 GB of heap, data in the `prooflix-opensearch-data` volume); then set
`PROOFLIX_SEARCH_URL=http://localhost:9200` in the System tab and restart the server. Indexing runs
about 40,000 objects a second on a laptop.

## Pipelines on many machines

With `compute.enabled`, every pipeline run gets a worker pod with its own Spark application, whose executors run on other machines. The
server only orchestrates. It needs Kubernetes 1.30 or later, a second image and a data lake that every machine can mount.

**1. Build both images** and push them to your registry:

```bash
docker build -t prooflix:0.1.0 -f products/ingestiq/Dockerfile .
docker build -t prooflix-spark:0.1.0 --target spark -f products/ingestiq/Dockerfile .
```

**2. Export the data lake and the source data** from an NFS server. The lake belongs to user and group 10001. NFS 4.1 is what we tried.

**3. Set the values:**

```yaml
dataLake: {volume: {enabled: true, accessModes: [ReadWriteMany], size: 10Ti}}
sourceData: {volume: {enabled: true, accessModes: [ReadOnlyMany], size: 1Ti}}
compute:
  enabled: true
  volumes:
    nfs: {server: files.internal, dataLakePath: /export/datalake, sourceDataPath: /export/source}
  defaultProfile: medium
```

The chart creates the volumes for the server's namespace and for the workers'. For another kind of share, create a `ReadWriteMany`
claim in each namespace, and name them in `dataLake.volume.existingClaim` and `compute.volumes.dataLakeClaim`. An NFS volume you make yourself
needs the mount options `acdirmin=0,acdirmax=0,lookupcache=pos`, which the chart's own volumes have: otherwise a machine may see the others' new files up to a
minute late. `prooflix storage-check` finds that too.

**4. Check the share before you allow several runs at once.** When two Spark applications commit to one table at the same moment, the share must let exactly one
of them create the commit file. From two or more machines, with pods that mount the lake:

```bash
prooflix storage-check /datalake --name first --writer 0 --of 2   # on one machine
prooflix storage-check /datalake --name first --writer 1 --of 2   # at the same time, on another
prooflix storage-check /datalake --name first --count 2           # when both are done
```

Only when it says `OK`, raise `compute.maxWorkers` (1 by default). Everything that writes to the lake must use the same log store,
tools outside Prooflix included: `spark.delta.logStore.file.impl=io.prooflix.delta.CreateOnceFileLogStore`
(`products/ingestiq/spark/delta-storage`).

| Choice | Why |
|---|---|
| Workers in a namespace of their own (`<release namespace>-compute`) | They run workspace code and may create pods, and a pod can mount any Secret of its namespace. The chart refuses the server's namespace |
| The server may create, see and delete Jobs there, see pods and read their logs | Nothing else, and nowhere else |
| Executors have no Kubernetes token | They never call its API |
| Network policy (`compute.networkPolicy`) | Workers reach the server, Unity Catalog, the Kubernetes API and each other. **A pipeline that reads a database or Kafka needs its address in `extraEgress`.** It works only if the cluster's network enforces policies |
| `compute.profiles` | What `small`, `medium` and `large` mean. Memory is the whole pod's: 20% of an executor and 30% of a worker, and at least 640 MiB, stays outside Java's heap. The smallest size is 1536Mi |

## Terraform (`deploy/terraform`)

Installs the chart with the `hashicorp/helm` provider (v3), so the chart stays
the single description of the Kubernetes resources. Variables cover the kube
context (default `kind-kind`), namespace, image, scheduler, volume size,
storage class and `extra_values` for any other chart value. A hash of the
chart's files is put on the pod, so editing a template rolls the pod on the
next `apply`. State is local (`terraform.tfstate`, git-ignored); the provider
lock file is committed.

## Local cluster workflow (kind)

```bash
docker build -t prooflix:dev -f products/ingestiq/Dockerfile .
kind load docker-image prooflix:dev
cd deploy/terraform && terraform init && terraform apply
kubectl port-forward svc/prooflix 8000:8000
```

After a code change, rebuild and load the image, then
`kubectl rollout restart deploy/prooflix`. `terraform destroy` removes the
release but keeps the volume.

## Limits of this setup

* Libraries an imported project needs must be in the image: the server's, or `prooflix-spark` with distributed runs.
* Without `compute.enabled`, Spark runs in local mode in the Prooflix pod: it scales with the pod's CPU and
  memory, not across nodes.
* Only folders under `/data` survive a pod restart; the folder picker can
  browse the whole container filesystem.
* Users with the Workspace or System tab can change code that runs on the server: give
  those tabs only to trusted people.
