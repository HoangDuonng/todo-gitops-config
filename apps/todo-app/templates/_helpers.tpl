{{/*
Expand the name of the chart.
*/}}
{{- define "todo-chart.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Create a default fully qualified app name.
We truncate at 63 chars because some Kubernetes name fields are limited to this (by the DNS naming spec).
If release name contains chart name it will be used as a full name.
*/}}
{{- define "todo-chart.fullname" -}}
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

{{/*
Create chart name and version as used by the chart label.
*/}}
{{- define "todo-chart.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "todo-chart.labels" -}}
helm.sh/chart: {{ include "todo-chart.chart" . }}
{{ include "todo-chart.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Selector labels
*/}}
{{- define "todo-chart.selectorLabels" -}}
app.kubernetes.io/name: {{ include "todo-chart.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
MySQL host: keep the external endpoint until the lab DB is verified and opted in.
*/}}
{{- define "todo-chart.mysqlHost" -}}
{{- if and .Values.mysql.enabled .Values.mysql.useForApp -}}
{{ .Values.mysql.name }}
{{- else -}}
{{ .Values.mysql.externalHost }}
{{- end -}}
{{- end }}

{{/* gormc v0.1.0 bypasses pool settings in debug/trace mode. */}}
{{- define "todo-chart.databasePoolEnv" -}}
{{- if .Values.databasePool.enabled }}
{{- if or (eq .Values.databasePool.logLevel "debug") (eq .Values.databasePool.logLevel "trace") }}
{{- fail "databasePool requires a non-debug/non-trace log level" }}
{{- end }}
- name: LOG_LEVEL
  value: {{ .Values.databasePool.logLevel | quote }}
- name: DB_MAX_CONN
  value: {{ .Values.databasePool.maxOpen | quote }}
- name: DB_MAX_IDE_CONN
  value: {{ .Values.databasePool.maxIdle | quote }}
- name: DB_MAX_CONN_IDE_TIME
  value: {{ .Values.databasePool.maxIdleSeconds | quote }}
{{- end }}
{{- end }}

{{/*
Create the name of the service account to use
*/}}
{{- define "todo-chart.serviceAccountName" -}}
{{- if .Values.serviceAccount.create }}
{{- default (include "todo-chart.fullname" .) .Values.serviceAccount.name }}
{{- else }}
{{- default "default" .Values.serviceAccount.name }}
{{- end }}
{{- end }}
