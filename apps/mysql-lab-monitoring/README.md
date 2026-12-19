# MySQL lab telemetry — candidate, not deployed

This manual Argo Application runs in **todo-app**, on infra, so it can project
only `ca.crt` from the existing `mysql-lab-tls` Secret. The exporter never mounts
the server key. No laptop process is a scrape dependency. No OCI datasource,
plugin, IAM, Terraform/Ansible change or managed-DB metric is used for this lab.

## Contract / least privilege

- Pin exporter v0.21.0; explicit global_status/global_variables only, four other
  default collectors disabled. Custom local Helm chart, no upstream chart dependency.
- Separate `lab_exporter` account: USAGE only, REQUIRE SSL, MAX_USER_CONNECTIONS=4.
  No PROCESS, REPLICATION CLIENT, global SELECT or GRANT OPTION. Verify against
  **MySQL 8.4.13** before accepting; never broaden grants just to make it scrape.
- `mysql-lab-exporter/my.cnf` supplies `tls=true`, CA, exact server DNS name and
  TLS minimum 1.2. TLS config keys are from exporter v0.21.0's config source.
- HTTP `/metrics` returning 200 is **not** DB health. Require `up=1`, `mysql_up=1`,
  exactly the two expected `mysql_exporter_collector_success` series both 1,
  fresh connections/max/running samples through at least three scrapes.
- Requests 25m/64Mi, limits 200m/128Mi; one replica, Recreate rollout. Measure
  overhead. Recreate deliberately introduces a monitoring gap on restart, so no
  restart/credential rotation while collecting baseline.
- Policy adds exporter/seed/db-lab → MySQL; exporter egress only MySQL/DNS. Existing
  `allow-monitoring` remains additive and allows other monitoring-namespace
  ingress. Do **not** claim exclusive isolation. Test expected allow/deny paths
  after separate approval; CNI being Ready is insufficient.
- HTTP metrics and internal API traffic are plaintext within the trusted lab
  cluster. MySQL traffic verifies TLS identity. This is not end-to-end mTLS.
- `'%'` DB hosts are a scoped lab trade-off: pod IPs change, identities separated
  by DB users and NetworkPolicies. It is not a host-based isolation guarantee.

## Grafana Explore panels (same UTC time range)

Use the existing Prometheus datasource; no new Grafana dashboard/UI rollout yet.

```promql
# DB CPU percent OF ITS 1-CORE CONTAINER LIMIT, not percent of infra node.
100 * sum(rate(container_cpu_usage_seconds_total{namespace="todo-app",pod="mysql-0",container="mysql"}[2m]))

# DB connections percent of SQL-effective max_connections.
100 * mysql_global_status_threads_connected{db_system="todo-mysql-lab"}
  / mysql_global_variables_max_connections{db_system="todo-mysql-lab"}

mysql_global_status_threads_running{db_system="todo-mysql-lab"}
mysql_up{db_system="todo-mysql-lab"}
mysql_exporter_collector_success{db_system="todo-mysql-lab"}

# Sampled state; missing/stale never means zero/healthy.
node_memory_MemAvailable_bytes{instance="todo-infra-vnic-dev"} / 1024^3
node_filesystem_avail_bytes{instance="todo-infra-vnic-dev",mountpoint="/",fstype="ext4"} / 1024^3
```

CPU comes from cAdvisor, connections from SQL exporter; they answer different
questions. Exporter globals do not measure SQL query p95, pool wait, per-query
CPU, disk latency attribution or RPC latency. Container CPU is a 2-minute rate,
not instantaneous peak. Track CPU throttle too; high CPU alone does not identify
a slow query. App pools have no exposed `sql.DB.Stats` metrics today: **pool wait
remains unmeasured**. Do not label pool saturation as proven from connections alone.

## Future live gate (not authorized by preparing this source)

Open Argo `mysql-lab-monitoring` Tree/Diff, Rancher `todo-app` and Grafana Explore
before any sync. Approve dedicated Secret/account first, then sync only this app.
Check correct CA/name success and wrong CA/name rejection with approved disposable
clients; SHOW GRANTS for each identity; verify both SHOW collectors without grants
beyond USAGE. These runtime tests have **not** run in this preparation.

Do not edit MySQL initialization SQL: that executes only with an empty datadir.
Do not restart MySQL, rotate existing app/root passwords, touch the PVC or point
the application back at the suspended OCI endpoint. Rollback exporter source via
Git only after approval; account/Secret removal is separately approved cleanup.

## Official sources

- https://github.com/prometheus/mysqld_exporter/blob/v0.21.0/config/config.go
- https://github.com/prometheus/mysqld_exporter/blob/v0.21.0/collector/global_status.go
- https://github.com/prometheus/mysqld_exporter/blob/v0.21.0/collector/global_variables.go
- https://dev.mysql.com/doc/refman/8.4/en/show-status.html
- https://dev.mysql.com/doc/refman/8.4/en/show-variables.html
- https://dev.mysql.com/doc/refman/8.4/en/user-resources.html
- https://kubernetes.io/docs/concepts/services-networking/network-policies/
