# syntax=docker/dockerfile:1
# IngestIQ in one image: the FastAPI server, which also serves the built React
# clients: the portal at / (sign-in, product tiles), IngestIQ under /ingestiq/,
# InsightIQ under /insightiq/, Monitoring under /monitoring/ and Settings & Management under /settings/. Build from the repository root, which is the context
# (the client uses the shared packages/ui); Dockerfile.dockerignore keeps it small:
#
#   docker build -t prooflix:dev -f products/ingestiq/Dockerfile .
#
# The repository layout is kept under /app (products/ingestiq/server, its client/dist,
# products/portal, products/insightiq, products/monitoring and products/settings client/dist), because
# server/prooflix/config.py finds the clients
# relative to the product folder.
#
# Spark is the execution engine of pipeline tasks, so the image also has Java 17
# (Eclipse Temurin, OpenJDK), PySpark (the server's "spark" extra) and the Spark
# packages pipelines use (Delta Lake, the Unity Catalog connector, Avro, and the
# JDBC drivers for Oracle, SQL Server, MySQL and PostgreSQL ingestion), fetched
# at build time so pods start without downloading anything.
#
# A second image, prooflix-spark, runs the workers of distributed runs and their Spark executors
# (Helm: compute.enabled; docs/distributed-compute-design.md). It shares the layers with Python, Java
# and Spark, and has no web clients:
#
#   docker build -t prooflix-spark:dev --target spark -f products/ingestiq/Dockerfile .

# Keep in step with workspaces' infra/config.py (the Spark 4.0 line)
ARG SPARK_PACKAGES="io.delta:delta-spark_4.0_2.13:4.3.1,io.unitycatalog:unitycatalog-spark_4.0_2.13:0.7.0,org.apache.spark:spark-avro_2.13:4.0.5,com.oracle.database.jdbc:ojdbc11:23.5.0.24.07,com.microsoft.sqlserver:mssql-jdbc:12.8.1.jre11,org.mariadb.jdbc:mariadb-java-client:3.5.11,org.postgresql:postgresql:42.7.4"

# --- Stage 1: build the React client ------------------------------------------
# The npm workspace (root package.json) holds the client and the shared UI package.
FROM node:20-slim AS client
WORKDIR /src
COPY package.json package-lock.json ./
COPY packages/ui/package.json packages/ui/
COPY products/ingestiq/client/package.json products/ingestiq/client/
COPY products/portal/client/package.json products/portal/client/
COPY products/insightiq/client/package.json products/insightiq/client/
COPY products/settings/client/package.json products/settings/client/
COPY products/monitoring/client/package.json products/monitoring/client/
RUN npm ci --workspace @prooflix/ingestiq-client --workspace @prooflix/portal-client \
    --workspace @prooflix/insightiq-client --workspace @prooflix/settings-client \
    --workspace @prooflix/monitoring-client --include-workspace-root
COPY packages/ui/ packages/ui/
COPY products/ingestiq/client/ products/ingestiq/client/
COPY products/portal/client/ products/portal/client/
COPY products/insightiq/client/ products/insightiq/client/
COPY products/settings/client/ products/settings/client/
COPY products/monitoring/client/ products/monitoring/client/
RUN npm run build --workspace @prooflix/ingestiq-client --workspace @prooflix/portal-client \
    --workspace @prooflix/insightiq-client --workspace @prooflix/settings-client \
    --workspace @prooflix/monitoring-client
COPY products/ingestiq/licences/npm.mjs products/ingestiq/licences/
RUN node products/ingestiq/licences/npm.mjs > /npm-licences.json

# --- Stage 2: Python, Java, Spark and the Prooflix package: both images ---------
FROM python:3.12-slim AS base
ARG SPARK_PACKAGES
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv
# Java for Spark (OpenJDK 17, GPLv2 with the Classpath Exception: free to use)
COPY --from=eclipse-temurin:17-jre /opt/java/openjdk /opt/java/openjdk
ENV JAVA_HOME=/opt/java/openjdk

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app/products/ingestiq/server
# Dependencies first, so code changes don't reinstall them
COPY products/ingestiq/server/pyproject.toml products/ingestiq/server/uv.lock products/ingestiq/server/.python-version ./
# uv's download cache is a build cache mount, so it never ends up in the image
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra spark --no-install-project
COPY products/ingestiq/server/prooflix ./prooflix
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --extra spark

# The user the server runs as; it owns the Spark package cache (Ivy writes to it)
RUN useradd --uid 10001 --create-home prooflix \
    && mkdir -p /data/workspaces /data/catalog /opt/spark-ivy \
    && chown -R prooflix:prooflix /data /opt/spark-ivy

# Fetch the Spark packages into /opt/spark-ivy once, so tasks resolve them offline.
# As the server's user, so the files need no chown (which would copy them into a
# second layer).
USER 10001
RUN .venv/bin/python -c "from pyspark.sql import SparkSession; \
SparkSession.builder.master('local[1]').config('spark.jars.packages', '${SPARK_PACKAGES}') \
.config('spark.jars.ivy', '/opt/spark-ivy').getOrCreate().stop()"

# --- The log store for lakes in a shared folder (spark/delta-storage), compiled against the image's own jars
FROM eclipse-temurin:17-jdk AS delta-storage
COPY --from=base /app/products/ingestiq/server/.venv/lib/python3.12/site-packages/pyspark/jars /spark
COPY --from=base /opt/spark-ivy/jars /delta
COPY products/ingestiq/spark/delta-storage /src
RUN /src/build.sh /spark /delta /prooflix-delta-storage.jar

# --- The image of distributed runs: worker (Spark driver) and executors ---------
FROM base AS spark
USER root
# tini and ps: what Spark's own entrypoint and decommission script use
RUN apt-get update && apt-get install -y --no-install-recommends tini procps && rm -rf /var/lib/apt/lists/*
COPY --from=apache/spark:4.0.5 /opt/entrypoint.sh /opt/decom.sh /opt/
ENV SPARK_HOME=/app/products/ingestiq/server/.venv/lib/python3.12/site-packages/pyspark
# Every jar is on Spark's own class path: nothing is resolved or sent to executors when a run starts
COPY --from=delta-storage /prooflix-delta-storage.jar $SPARK_HOME/jars/
RUN --mount=type=bind,source=products/ingestiq/spark/link_jars.py,target=/link_jars.py \
    .venv/bin/python /link_jars.py /opt/spark-ivy/jars $SPARK_HOME/jars \
    && mkdir /work && chown prooflix:prooflix /work && chmod 755 /opt/entrypoint.sh /opt/decom.sh
RUN --mount=type=bind,source=products/ingestiq/licences,target=/licences \
    echo '[]' > /tmp/none.json \
    && PYTHONDONTWRITEBYTECODE=1 .venv/bin/python /licences/collect.py /tmp/none.json /opt/spark-ivy /app/THIRD-PARTY-LICENSES.txt \
    && rm /tmp/none.json
ENV PATH="/app/products/ingestiq/server/.venv/bin:$JAVA_HOME/bin:$PATH" \
    PYSPARK_PYTHON=/app/products/ingestiq/server/.venv/bin/python \
    PYSPARK_DRIVER_PYTHON=/app/products/ingestiq/server/.venv/bin/python
USER 10001
WORKDIR /work
ENTRYPOINT ["/opt/entrypoint.sh"]
CMD ["prooflix", "worker"]

# --- The server (the default image) ---------------------------------------------
FROM base AS server
ARG SPARK_PACKAGES
# What the image has from others, with the licence texts. The build stops at a package whose
# licence is unknown or doesn't fit (GPL libraries): see licences/collect.py
USER root
RUN --mount=type=bind,source=products/ingestiq/licences,target=/licences \
    --mount=type=bind,from=client,source=/npm-licences.json,target=/npm-licences.json \
    PYTHONDONTWRITEBYTECODE=1 .venv/bin/python /licences/collect.py /npm-licences.json /opt/spark-ivy /app/THIRD-PARTY-LICENSES.txt

COPY --from=client /src/products/ingestiq/client/dist /app/products/ingestiq/client/dist
COPY --from=client /src/products/portal/client/dist /app/products/portal/client/dist
COPY --from=client /src/products/insightiq/client/dist /app/products/insightiq/client/dist
COPY --from=client /src/products/settings/client/dist /app/products/settings/client/dist
COPY --from=client /src/products/monitoring/client/dist /app/products/monitoring/client/dist

# Workspaces (each a folder of pipelines, code and run history) and the catalog
# live under /data, which the Helm chart mounts as a persistent volume.
ENV PATH="/app/products/ingestiq/server/.venv/bin:$JAVA_HOME/bin:$PATH" \
    PROOFLIX_WORKSPACES=/data/workspaces \
    PROOFLIX_CATALOG=/data/catalog \
    PROOFLIX_HOME=/data/.prooflix \
    PROOFLIX_SPARK_PACKAGES=${SPARK_PACKAGES} \
    PROOFLIX_SPARK_IVY=/opt/spark-ivy

USER 10001

EXPOSE 8000
CMD ["sh", "-c", "mkdir -p \"$PROOFLIX_WORKSPACES\" \"$PROOFLIX_CATALOG\" && exec prooflix serve --host 0.0.0.0 --port 8000"]
