# Read-only evidence export. Not a safety watchdog or a VALID/PASS verdict.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Kubeconfig,
    [Parameter(Mandatory = $true)][DateTimeOffset]$Start,
    [Parameter(Mandatory = $true)][DateTimeOffset]$End,
    [Parameter(Mandatory = $true)][string]$ConfigRevision,
    [Parameter(Mandatory = $true)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
if ($End -le $Start) { throw 'End must be later than Start.' }
if (Test-Path $OutputDirectory) { throw 'Use a new evidence directory; existing results are never overwritten.' }
$null = New-Item -ItemType Directory -Path $OutputDirectory
$base = '/api/v1/namespaces/monitoring/services/http:prometheus-monitoring-kube-prometheus:9090/proxy/api/v1/query_range'
$queries = [ordered]@{
    containerCpuCores2m = 'sum by(namespace,pod,container)(rate(container_cpu_usage_seconds_total{namespace=~"todo-app|nginx-gateway|loadtest|kube-system|monitoring",container!="",container!="POD"}[2m]))'
    containerMemoryBytes = 'sum by(namespace,pod,container)(container_memory_working_set_bytes{namespace=~"todo-app|nginx-gateway|loadtest|kube-system|monitoring",container!="",container!="POD"})'
    containerMemoryLimits = 'kube_pod_container_resource_limits{namespace=~"todo-app|nginx-gateway|loadtest|kube-system|monitoring",resource="memory",unit="byte"}'
    containerOomEvents = 'container_oom_events_total{namespace=~"todo-app|nginx-gateway|loadtest|kube-system|monitoring",container!="",container!="POD"}'
    throttlePeriodPercent2m = '100 * sum by(namespace,pod,container)(rate(container_cpu_cfs_throttled_periods_total{namespace=~"todo-app|nginx-gateway|loadtest|monitoring",container!="",container!="POD"}[2m])) / sum by(namespace,pod,container)(rate(container_cpu_cfs_periods_total{namespace=~"todo-app|nginx-gateway|loadtest|monitoring",container!="",container!="POD"}[2m]))'
    dbCpuPercentOfOneCore2m = '100 * sum(rate(container_cpu_usage_seconds_total{namespace="todo-app",pod="mysql-0",container="mysql"}[2m]))'
    dbConnections = 'mysql_global_status_threads_connected{db_system="todo-mysql-lab"}'
    dbMaxConnections = 'mysql_global_variables_max_connections{db_system="todo-mysql-lab"}'
    dbRunning = 'mysql_global_status_threads_running{db_system="todo-mysql-lab"}'
    exporterUp = 'up{namespace="todo-app",service="mysql-lab-exporter"}'
    mysqlUp = 'mysql_up{db_system="todo-mysql-lab"}'
    collectorSuccess = 'mysql_exporter_collector_success{db_system="todo-mysql-lab"}'
    gatewayRequestsCounter = 'nginx_http_requests_total{namespace="nginx-gateway",service="gateway-nginx-metrics"}'
    gatewayRequestsPerSecond2m = 'sum(rate(nginx_http_requests_total{namespace="nginx-gateway",service="gateway-nginx-metrics"}[2m]))'
    gatewayConnectionsCounter = 'nginx_http_connections_total{namespace="nginx-gateway",service="gateway-nginx-metrics"}'
    availableReplicas = 'kube_deployment_status_replicas_available{namespace="todo-app",deployment=~"auth-service|user-service|task-service|gateway|todo-fe"}'
    desiredReplicas = 'kube_deployment_spec_replicas{namespace="todo-app",deployment=~"auth-service|user-service|task-service|gateway|todo-fe"}'
    restarts = 'kube_pod_container_status_restarts_total{namespace=~"todo-app|loadtest"}'
    nodeMemAvailable = 'node_memory_MemAvailable_bytes'
    nodeDiskAvailable = 'node_filesystem_avail_bytes{mountpoint="/",fstype!~"tmpfs|overlay"}'
    nodeCpuBusyCores2m = 'sum by(instance)(rate(node_cpu_seconds_total{mode!="idle"}[2m]))'
    nodeConditions = 'kube_node_status_condition{condition=~"Ready|MemoryPressure|DiskPressure|PIDPressure"}'
    pendingPods = 'kube_pod_status_phase{namespace=~"todo-app|loadtest",phase="Pending"}'
    controlPlaneUp = 'up{job=~"apiserver|kube-etcd"}'
}
$missing = @()
foreach ($entry in $queries.GetEnumerator()) {
    $url = $base + '?start=' + $Start.ToUnixTimeSeconds() + '&end=' + $End.ToUnixTimeSeconds() + '&step=30&query=' + [uri]::EscapeDataString($entry.Value)
    $raw = & kubectl --kubeconfig $Kubeconfig get --raw $url
    if ($LASTEXITCODE -ne 0) { throw "Query transport failed: $($entry.Key). Preserve partial evidence." }
    $response = $raw | ConvertFrom-Json
    $record = @{capturedAt=[DateTimeOffset]::Now.ToString('o'); start=$Start.ToString('o'); end=$End.ToString('o');
        stepSeconds=30; configRevision=$ConfigRevision; promql=$entry.Value; response=$response}
    $record | ConvertTo-Json -Depth 30 | Set-Content -Encoding UTF8 (Join-Path $OutputDirectory "$($entry.Key).json")
    if ($response.status -ne 'success' -or @($response.data.result).Count -eq 0) { $missing += $entry.Key }
}
@{missing=$missing; gate='UNASSESSED: review freshness, coverage, label/cardinality, values and safety events manually'} |
    ConvertTo-Json -Depth 5 | Set-Content -Encoding UTF8 (Join-Path $OutputDirectory 'collection-status.json')
if ($missing.Count) { throw "Missing required series: $($missing -join ', '). No load gate PASS." }
Write-Output 'Evidence exported. Non-empty data alone does not establish freshness, coverage or a VALID run.'
