{{- define "prooflix.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "prooflix.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "prooflix.selectorLabels" -}}
app.kubernetes.io/name: {{ include "prooflix.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{- define "prooflix.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
{{ include "prooflix.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "prooflix.claimName" -}}
{{- default (include "prooflix.fullname" .) .Values.persistence.existingClaim }}
{{- end }}

{{/*
The data lake PVC name.
*/}}
{{- define "prooflix.dataLakeClaimName" -}}
{{- if .Values.dataLake.volume.existingClaim }}
{{- .Values.dataLake.volume.existingClaim }}
{{- else }}
{{- printf "%s-datalake" (include "prooflix.fullname" .) }}
{{- end }}
{{- end }}

{{/*
PROOFLIX_DATA_LAKE: dataLake.path, else the data lake volume's mount path, else "" (each workspace's data/).
*/}}
{{- define "prooflix.dataLakePath" -}}
{{- if .Values.dataLake.path }}
{{- .Values.dataLake.path }}
{{- else if .Values.dataLake.volume.enabled }}
{{- .Values.dataLake.volume.mountPath }}
{{- end }}
{{- end }}

{{/*
The source data PVC name.
*/}}
{{- define "prooflix.sourceDataClaimName" -}}
{{- if .Values.sourceData.volume.existingClaim }}
{{- .Values.sourceData.volume.existingClaim }}
{{- else }}
{{- printf "%s-source-data" (include "prooflix.fullname" .) }}
{{- end }}
{{- end }}

{{/*
PROOFLIX_SOURCE_DATA: sourceData.path, else the source data volume's mount path, else "" (each workspace's source/).
*/}}
{{- define "prooflix.sourceDataPath" -}}
{{- if .Values.sourceData.path }}
{{- .Values.sourceData.path }}
{{- else if .Values.sourceData.volume.enabled }}
{{- .Values.sourceData.volume.mountPath }}
{{- end }}
{{- end }}


{{/* The Unity Catalog server the pipelines use */}}
{{- define "prooflix.unityCatalogUri" -}}
{{- if .Values.unityCatalog.uri }}
{{- .Values.unityCatalog.uri }}
{{- else if .Values.unityCatalog.enabled }}
{{- printf "http://%s-unitycatalog.%s:%v" (include "prooflix.fullname" .) .Release.Namespace .Values.unityCatalog.port }}
{{- end }}
{{- end }}

{{/* Where the workers of distributed runs and their executors are created */}}
{{- define "prooflix.computeNamespace" -}}
{{- .Values.compute.namespace | default (printf "%s-compute" .Release.Namespace) }}
{{- end }}

{{/*
What the server needs to create workers (PROOFLIX_COMPUTE_CONFIG; prooflix/compute.py reads it). No secrets.
*/}}
{{- define "prooflix.computeConfig" -}}
{{- $c := .Values.compute }}
{{- if not .Values.dataLake.volume.enabled }}
{{- fail "compute.enabled needs dataLake.volume.enabled: workers and executors on other machines read and write the lake" }}
{{- end }}
{{- if not (has "ReadWriteMany" .Values.dataLake.volume.accessModes) }}
{{- fail "compute.enabled needs dataLake.volume.accessModes to be [ReadWriteMany]: many machines mount the lake" }}
{{- end }}
{{- $volumes := list (dict "name" "datalake" "claim" (include "prooflix.computeDataLakeClaim" .) "mount_path" .Values.dataLake.volume.mountPath "read_only" false) }}
{{- if .Values.sourceData.volume.enabled }}
{{- $volumes = append $volumes (dict "name" "source-data" "claim" (include "prooflix.computeSourceDataClaim" .) "mount_path" .Values.sourceData.volume.mountPath "read_only" .Values.sourceData.volume.readOnly) }}
{{- end }}
{{- $config := dict
  "instance" (include "prooflix.fullname" .)
  "server_url" (printf "http://%s.%s:%v" (include "prooflix.fullname" .) .Release.Namespace .Values.service.port)
  "profiles" $c.profiles
  "default_profile" $c.defaultProfile
  "volumes" $volumes
  "env" $c.env
  "spark_conf" $c.sparkConf
  "worker_service_account" "prooflix-worker"
  "executor_service_account" "prooflix-executor"
  "image_pull_policy" $c.image.pullPolicy
  "image_pull_secrets" $c.imagePullSecrets
  "pod_security_context" .Values.podSecurityContext
  "security_context" .Values.securityContext
  "worker" (dict "node_selector" $c.worker.nodeSelector "tolerations" $c.worker.tolerations "priority_class" $c.worker.priorityClassName)
  "executor" (dict "node_selector" $c.executor.nodeSelector "tolerations" $c.executor.tolerations "priority_class" $c.executor.priorityClassName)
}}
{{- toJson $config }}
{{- end }}

{{- define "prooflix.computeDataLakeClaim" -}}
{{- .Values.compute.volumes.dataLakeClaim | default "prooflix-datalake" }}
{{- end }}
{{- define "prooflix.computeSourceDataClaim" -}}
{{- .Values.compute.volumes.sourceDataClaim | default "prooflix-source-data" }}
{{- end }}

{{- define "prooflix.unityCatalogClaimName" -}}
{{- if .Values.unityCatalog.persistence.existingClaim }}
{{- .Values.unityCatalog.persistence.existingClaim }}
{{- else }}
{{- printf "%s-unitycatalog" (include "prooflix.fullname" .) }}
{{- end }}
{{- end }}

{{/* Its own name label, so the Prooflix Service never selects the Unity Catalog pod */}}
{{- define "prooflix.unityCatalogSelectorLabels" -}}
app.kubernetes.io/name: {{ include "prooflix.name" . }}-unitycatalog
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: unitycatalog
{{- end }}

{{- define "prooflix.postgresName" -}}
{{- printf "%s-postgres" (include "prooflix.fullname" .) }}
{{- end }}

{{- define "prooflix.postgresSecretName" -}}
{{- .Values.postgres.auth.existingSecret | default (include "prooflix.postgresName" .) }}
{{- end }}

{{- define "prooflix.postgresSelectorLabels" -}}
app.kubernetes.io/name: {{ include "prooflix.name" . }}-postgres
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: postgres
{{- end }}

{{- define "prooflix.opensearchName" -}}
{{- printf "%s-opensearch" (include "prooflix.fullname" .) }}
{{- end }}

{{- define "prooflix.opensearchSelectorLabels" -}}
app.kubernetes.io/name: {{ include "prooflix.name" . }}-opensearch
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: opensearch
{{- end }}

{{- define "prooflix.metricsServerName" -}}
{{- printf "%s-metrics-server" (include "prooflix.fullname" .) }}
{{- end }}

{{- define "prooflix.metricsServerSelectorLabels" -}}
app.kubernetes.io/name: {{ include "prooflix.name" . }}-metrics-server
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/component: metrics-server
{{- end }}

{{/*
"true" when this release runs metrics-server. A cluster can have only one (its APIService has a fixed
name), so "auto" installs it where there is none and keeps the one this release installed before.
Without a cluster to ask (helm template), "auto" leaves it out.
*/}}
{{- define "prooflix.metricsServerEnabled" -}}
{{- $mode := toString .Values.metricsServer.enabled }}
{{- if not (has $mode (list "auto" "true" "false")) }}
{{- fail (printf "metricsServer.enabled is %q: use auto, true or false" $mode) }}
{{- end }}
{{- if and .Values.monitoring.enabled (not .Values.monitoring.prometheus.url) }}
{{- if eq $mode "true" }}true
{{- else if and (eq $mode "auto") (lookup "v1" "Namespace" "" "kube-system") }}
{{- $api := lookup "apiregistration.k8s.io/v1" "APIService" "" "v1beta1.metrics.k8s.io" }}
{{- $notes := dig "metadata" "annotations" dict $api | default dict }}
{{- if not $api }}true
{{- else if and (eq (get $notes "meta.helm.sh/release-name") .Release.Name) (eq (get $notes "meta.helm.sh/release-namespace") .Release.Namespace) }}true
{{- end }}
{{- end }}
{{- end }}
{{- end }}

{{/*
"true" when metrics-server doesn't check the kubelets' certificates. "auto": only on kind, whose nodes
have self-signed ones.
*/}}
{{- define "prooflix.kubeletInsecureTls" -}}
{{- $mode := toString .Values.metricsServer.kubeletInsecureTls }}
{{- if not (has $mode (list "auto" "true" "false")) }}
{{- fail (printf "metricsServer.kubeletInsecureTls is %q: use auto, true or false" $mode) }}
{{- end }}
{{- if eq $mode "true" }}true
{{- else if eq $mode "auto" }}
{{- $nodes := (lookup "v1" "Node" "" "").items | default list }}
{{- $other := 0 }}
{{- range $nodes }}
{{- if not (hasPrefix "kind://" (dig "spec" "providerID" "" .)) }}{{- $other = add1 $other }}{{- end }}
{{- end }}
{{- if and $nodes (eq (int $other) 0) }}true{{- end }}
{{- end }}
{{- end }}
