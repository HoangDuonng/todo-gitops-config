# Step 03 preparation — local candidate, no live approval

**OCI Gateway API migration:** For runs after cutover, k6 uses `http://gateway-nginx.nginx-gateway.svc.cluster.local` through Todo's `HTTPRoute`. `collect-metrics.ps1` exports NGF OSS gateway-wide request counts/rate and connection counts; use k6 for Todo latency and errors. The ingress-nginx queries and results described in earlier lab runs are historical. See the [cutover runbook](../../platform/nginx-gateway-fabric/README.md). The migration does not arm a run.

Baseline question: what **end-to-end** list-task throughput meets p95 <300ms
and contract error rate <1%, with fixed 3 replicas and the same 50k-task dataset?
No HPA/PDB, index/query/app-code changes or Step 04. `RPS/3` is a normalized
average, not independently measured task-pod capacity.

## Approved preparation package — diff review before delivery

The user approved LOCAL preparation, not commit/push/merge or live execution.
The agreed path is k6 in the cluster via internal ingress, not public-IP TLS or
a Windows/Internet generator. The existing seed/run/export defaults remain off.

- `argocd/applications/promtail.yaml`: memory limit100Mi ->128Mi, request50Mi
  unchanged. A future merge into the watched branch can roll five Promtail pods;
  the potential ceiling rises28Mi/node, but this does not create node RAM.
- `argocd/applications/monitoring.yaml`: enable the Prometheus remote-write
  receiver. A future watched-branch merge can roll Prometheus and add ingestion
  CPU/RAM/disk. No public endpoint or Prometheus resource increase is added.
- IaC `todo-oci/ansible/playbooks/external-secrets-setup.yml`: pin operator,
  webhook and cert-controller to `workload=infrastructure`, retaining Helm user
  values. The `external_secrets_placement` tag selects only upgrade/readiness,
  not pre-pull/bootstrap/Pending-pod cleanup; do not run the whole playbook.
  Relocation rolls three deployments and may interrupt secret/webhook service.
  The previous ~138Mi working set is an estimate, not guaranteed reclaimed RAM.
- Reuse the manual exporter, separate credentials/account, 50k seed and2Gi
  results PVC described below, with individual UI stops before execution.
  No changes to Tempo storage/placement, backend pools, app replicas or ingress.

After preparation, review fresh all-node headroom and real telemetry. Keep the
same safety floors; failure blocks the probe, not permission to lower a guard.
Seed is separately monitored and not covered by the k6 watchdog. The first
approved run is probe2iterations/s60s, never an automatic baseline follow-on.
The pool overlay and baseline sections below remain later candidates, outside
this minimal probe package. Master/control-plane placement gates still apply.

## What would change, and what would not

| Candidate | Future impact / trade-off | Default now |
| --- | --- | --- |
| `apps/todo-app/values-step03.yaml` | Roll auth/user/task to LOG_LEVEL=info, max open6/idle3, retain default idle timeout3600s; fewer SQL debug logs and potentially more pool queueing | Not included in todo-app Application; existing rendered resources unchanged |
| `mysql-lab-monitoring` | One small exporter on infra + SQL connections; no DB restart | Manual app, separate approval to sync |
| `prepare-credentials.ps1` | Three new Secrets, two least-privilege SQL users, one synthetic API account | Script never invoked by chart; requires explicit action/live switch |
| loadtest chart | ConfigMaps, optional seed Job in todo-app or k6 Job on master, never both | Both Jobs disabled; no sync hooks |
| results/export | Separate 2Gi Retain PVC on master and optional read-only reader Pod; no MySQL data volume access | Both disabled |

### RAM watchdog + visible UI — local source, not deployed

No permission to deploy/run is implied. A k6 Job now includes a Python watchdog
(request10m/32Mi, limit100m/64Mi), sharing only a 1Mi control volume and the run
results directory. Total Pod memory request288Mi / limit1088Mi. No Kubernetes
token, RBAC, Job deletion permission, root/app/API credential or laptop dependency
is added to the watchdog. It queries the internal Prometheus read-only.

- Before any API traffic: require an explicit inventory of all five node names,
  roles, fresh node/container/DB signals and an enabled remote-write receiver.
  A missing node/signal, stale timestamp, non-finite value, failed query
  or unsafe value blocks startup. Metric timestamps are checked with
  the latest raw sample: `selector[45s]` for node and DB series, `selector[90s]`
  for the container query because kubelet/cAdvisor is scraped every30s with
  honored housekeeping timestamps (`[30s]` for heartbeat), never the
  instant-expression evaluation timestamp. CPU deltas use the exact original
  scrape timestamps; repeated polls of the same scrape do not unlock startup.
- Proposed floors: master2048MiB, infra1024MiB, each worker768MiB MemAvailable;
  root filesystem free>=10GiB on every node. These cannot be silently lowered.
  Worker3's previous ~596MiB snapshot would BLOCK, not authorize a run. Refresh
  preflight and address headroom through a separate reviewed change if needed.
- Stop on unhealthy/pressure node, container working set>=85% memory limit,
  any visible container OOM history, missing inventory/OOM coverage, DB connections
  >80% max, or MySQL CPU>0.8 core between consecutive distinct scrapes.
  OOM-history blocking is deliberately conservative; investigate rather than reset.
  Startup waits for two distinct MySQL CPU scrapes. Limits come from fresh KSM
  `kube_pod_container_resource_limits{resource="memory",unit="byte"}`, not the
  absent cAdvisor spec-limit metric. Containers with fresh KSM inventory but no
  configured memory limit have only the node-headroom guard, not an invented cap.
- Poll every5s after bounded HTTP calls (2s each). Supervisor checks its heartbeat
  every1s: missing/older than15s or explicit stop => interrupt k6, force kill after
  at most10s grace. Watchdog death/OOM is therefore fail-closed while the supervisor
  can still run. No Kubernetes API request is needed to stop traffic.
- Before k6 starts, the supervisor waits at most120s for the safe gate: this
  budget includes the watchdog's30s inventory delay, a distinct CPU scrape within
  the freshness window (45s node/DB, 90s container), query/poll time and margin. No API load runs
  during this wait. Missing ready still exits97; timeout is identified separately
  in supervisor-stop.json and container logs. A guard stop remains immediate.
- New containers from an HPA scale-up can lag KSM inventory by one scrape
  (30s). The watchdog grants `WATCHDOG_INVENTORY_GRACE_SECONDS` (default 60)
  only for the inventory/OOM-presence verdict; memory-limit, OOM-event, node,
  disk and DB checks still run every iteration.
- Keep the actual k6 exit in `exit-code.txt`; supervisor/guard safety failure is
  exit97 and a separate `supervisor-stop.json` / `safety-stop.json`. A safety stop
  makes the report INVALID even if k6 exited0. A failed preflight has no fabricated
  k6 exit/summary. Existing run directories are never overwritten.

### Startup verification profile — Pod gate proof, no Todo traffic

`run.profile=startup` is a separate explicit approval to prove the safety-gate
startup path in a real Pod. It is not a load run and does not replace probe/UI
data verification. The chart still requires `run.enabled=true`,
`results.enabled=true`, `exportEnabled=false`, a new `runId`/`jobName`, the same
five-node inventory and `run.uiConfirmed=true` after the UI stop;
`uiDataVerified` is not required because no Todo data or UI heartbeat runs.

- `run.sh` waits for `/control/ready` with the same 120s budget and unchanged
  watchdog/freshness/CPU/floors. On ready it logs
  `{"event":"startup_verified","attempts":N}`, touches `/control/done` and exits
 0 without touching `/control/started` or launching k6. The watchdog therefore
  requires no `k6_lab_heartbeat` and exits 0 on `done`; a guard stop still exits
 97 with `safety-stop.json`.
- For this profile the k6 container omits `BASE_URL`, `TEST_EMAIL`,
  `TEST_PASSWORD`/`loadtest-credentials` and remote-write env; no Todo API
  request or credential is used. It writes no `exit-code.txt`, samples or
  summary. Evidence is Job Complete, both container exits 0 and the log event
  (capture from Rancher/kubectl logs before TTL/prune).
- After the result, disarm and prune the startup-check Job separately like any
  other run; never reuse its `runId` for probe/baseline.

### Failure-test profile — constant 200 iterations/s for Step06

`run.profile=failure` is the fault-injection profile for Step06 only. It uses
`constant-arrival-rate` at **200 iterations/s** (the rate proven under SLO in
Step05) for **600s**: a 120s stabilization window tagged `warmup`, then 480s
tagged `steady`. 50 preallocated / 200 max VUs. The operator deletes exactly one
`task-service` pod inside `steady`, after the UI is open and the rate is stable;
PDB does not cover a direct pod deletion because it bypasses the Eviction API.
Measure the 60s window `[t0,t0+60s]` in Grafana/Prometheus: the summary's
`steady` row is the whole phase, not that 60s window. The chart still requires
`run.enabled=true`, `results.enabled=true`, `exportEnabled=false`, a new
`runId`/`jobName`, the five-node inventory and `run.uiConfirmed=true`; no
`uiDataVerified` flag is needed because this is not a baseline.

### Mixed read/write profile — Step08 80/20

`run.profile=mixed` runs two `constant-arrival-rate` scenarios for 600s
(120s `warmup` + 480s `steady`): **320 read/s** (`GET /tasks/v1/tasks`) and
**80 write/s** (`POST`, `PATCH`, `DELETE` in a per-VU create → update → delete
cycle), 400 HTTP requests/s total. Writes carry a `step06-write-<runId>-` title
marker for cleanup. Thresholds: read p95 <300ms and error <1%; write p95 <1s
and error <1% (a guard, not a production SLO); dropped iterations 0. Use this
only for the approved Step08 drill, 1–2 short runs, never 24/7.

**Not a guarantee against OOM/node freeze:** normal scrape30s + polling/transport
and shutdown delay remain; kernel pressure can happen between samples, and both
containers may be starved together. Keep operator observation/emergency stop and
the capacity/etcd gates. This watchdog covers the k6 run, NOT the separate seed Job.
Pending/SLO/Argo/control-plane CPU-latency sustained rules below remain operator
stop conditions, not newly implemented automatic checks.

### UI data is a prerequisite, not just Job Running

k6 now writes BOTH timestamped JSON and `experimental-prometheus-rw`, with
`testid=runId` (the existing k6 Prometheus dashboard filter), bounded labels,
5s push, p95/p99/avg/min/max trend statistics and stale markers on completion.
The receiver key is now in monitoring's embedded Helm values in this LOCAL diff;
the redundant inactive values candidate was removed. It is not deployed yet.
That Application auto-syncs, so a future watched-branch merge is a rollout/UI
gate, not a harmless delivery-only step. Show the diff and wait for readiness.
Receiver ingestion adds Prometheus memory/CPU/TSDB disk; do not raise its2Gi
limit or expose `/api/v1/write` publicly to make this work. Internal reachability
is not authentication: review network access separately before enabling it.

1. Open Grafana **k6 Prometheus**, datasource Prometheus, Last5minutes, refresh5s;
   also open node MemAvailable, monitoring/container memory, DB and control-plane
   panels. Ask the user to confirm readiness, then set `run.uiConfirmed=true`
   only for the separately approved run.
2. First approve a **probe**: 2 iterations/s for60s, 2 preallocated/4max VUs;
   no automatic follow-on baseline. `run.profile=probe` is the default, Jobs remain
   disabled. Select its exact **Test ID**; choose p95/p99 rather than None if that
   dashboard's Trend Metrics Query requires it. Verify actual HTTP requests/RPS,
   latency, failures and VUs in the UI. An API query is supporting evidence,
   not proof that the user can see a correctly configured dashboard.
3. Watchdog requires at least one fresh `k6_lab_heartbeat{testid="<runId>"}` in
   Prometheus within45s of noticing k6 startup and throughout the active run
   (heartbeat value and underlying sample both <=30s old). More than one series
   for the same testid is valid (setup/VU tag differences); do not require exactly
   one. A broken write path holds/stops,even when k6 itself only logs a remote-write
   error. If UI panels remain empty or misleading, stop/hold and fix their queries;
   do not begin the baseline.
4. Record probe/UI evidence and wait for the user to finish viewing it. A baseline
   render requires `run.profile=baseline`, `run.uiDataVerified=true`, a new run ID
   and another explicit run/UI approval. These flags are human acknowledgements,
   not an automated Grafana screenshot check. Choose the new Test ID for each run.

Prometheus Explore checks (exact run filter, no secrets):
`k6_http_reqs_total{testid="<runId>"}`, `k6_http_req_duration_p95{testid="<runId>"}`,
`k6_http_req_duration_p99{testid="<runId>"}`, `k6_lab_heartbeat{testid="<runId>"}`.
Stale markers end instant-query visibility after completion; use the run's
absolute time range to review it. Built-in duration metrics are seconds and
cumulative trend-stat snapshots, NOT rolling per-plateau percentiles; JSON remains
the source for exact dispatch-cohort p95/p99. The UI is for live observation.

Pool steady-state upper bound after activation: 9×6=54 backend connections,
plus exporter account cap4 and seed cap1 =59 of max100. Example with 3 extra
backend pods: 72+4+1=77. **Not a hard whole-cluster bound**: terminating pods,
migrations and other clients can add connections. No rollouts/migrations during
baseline; reserve at least20 connections, inventory other clients and verify
effective settings first. Do not increase max_connections on this 1-core DB to
hide pressure. LOG_LEVEL=info is required because gormc v0.1.0 bypasses all pool
settings in debug/trace. Pool/log changes define a NEW baseline configuration;
they do not prove an improvement over Step02 idle evidence.

## Credentials / seed

The proposed local-Secret exception is **not approved for execution** yet.
Each `prepare-credentials.ps1` action needs its own approval. `-WhatIf` returns
before any cluster/API call; without `-ApprovedLive` the script refuses to run.
No password/token is stored in source, files or arguments; generated values pass
to kubectl over stdin. Disable PowerShell transcript/debug and HTTP debugging.
Kubernetes Secrets are not a Vault replacement: RBAC/etcd security and secure
backup remain limitations. Never copy kubeconfig/client keys or DB state.

1. `ApiSecret`: create-only `loadtest/loadtest-credentials`, random24-character
   API password (app accepts 8..30). Existing Secret is retained, never rotated.
2. `DbSecrets`: create-only `todo-app/mysql-lab-exporter` and `loadtest-seed-db`;
   independent 256-bit passwords in client configs, verified CA/server identity.
3. `ExporterUser` / `SeedUser`: use the existing root credential **inside mysql-0
   only**, through the local socket, to administer dedicated users. Do not copy
   root/app password into any new Secret. This is the single, reviewed procedural
   credential exception, not ad-hoc configuration editing. No CREATE USER/GRANT
   is executed by Helm/init SQL. Partial failure needs inspection, not blind retry.
   Existing SQL user causes a stop; no automatic password/grant reconciliation.
4. `RegisterUser`: API POST through an approved localhost ingress port-forward
   (kubectl transport encrypted, not public plaintext). Only HTTP400 with exact
   `message="email has existed"` may proceed as an existing user; login must pass.
   No API call is executed in the default/chart sync path.

SQL privileges: exporter USAGE only/cap4/REQUIRE SSL; seed cap1/REQUIRE SSL,
SELECT(user_id,email) auths, SELECT(id) users, SELECT/INSERT tasks and CREATE
TEMPORARY TABLES on todo-task solely for fail-fast guard assertions. No UPDATE,
DELETE, persistent DDL, global SELECT, PROCESS, GRANT OPTION or app credential.
`'%'` host is a disclosed lab trade-off; see telemetry README for additive policies.

Seed uses one connection, named lock, InnoDB transaction and deterministic 1..50000
numbers; no information_schema row-count trick. It verifies exactly one auth,
`auths.user_id` exists in users, and counts only that user's tasks. Empty → 50000
(45000 doing/5000 done); >=50000 with >=45000 doing → verified skip; partial or
invalid dataset → non-zero, no append/delete/reseed. No queries/indexes are tuned.
Demo migrations may have inserted tasks for IDs1..3 before registration; a new
account with any such partial data must stop, not silently overwrite or append.

## Step 04 db-lab — read-only EXPLAIN measurement (run, disarmed)

Step04 adds a disarmed-by-default `dbLab` Job and the SQL ConfigMap
`loadtest-db-lab` in namespace `todo-app` (files
`scripts/db-lab-main.sql`, `scripts/db-lab-small-user.sql`). Default renders
only ConfigMaps; no Job, no hook, no auto-sync. Enabling `dbLab.enabled=true`
is manual-sync only, requires a fresh `dbLab.jobName`, and fails if `seed` or
`run` is enabled at the same time. **Run 20/12/2026:** `db-lab-step04-02`
completed in 5s on MySQL 8.4.13 (read-only; full log/evidence kept outside
this repo); the Job was then disarmed and pruned, ConfigMaps/PVC/Secret were
kept. Job `db-lab-step04-01` first failed with timeout 110 because the
`mysql-lab-observers` NetworkPolicy in `apps/mysql-lab-monitoring` lacked the
`app: db-lab` selector; commit `f9497d6` added it with a cross-chart contract
test, and `08e8d87` reran the Job as `db-lab-step04-02`. The source stays
disarmed (`dbLab.enabled: false`); a rerun needs a fresh `jobName`.

- Credential: existing `todo-app/loadtest-seed-db` (`lab_seed`, TLS
  `VERIFY_IDENTITY`, `MAX_USER_CONNECTIONS 1`, SELECT on `tasks` and
  `(user_id,email)` on `auths`). No root/app secret, no secret printed, no
  password on the command line; the client reads `/etc/db-lab/my.cnf`.
- The Job resolves `loadtest@example.com`'s numeric `user_id` (fail-fast unless
  exactly one positive numeric id), lists the dataset by status, prints
  `SHOW INDEX`, and runs `EXPLAIN` + `EXPLAIN ANALYZE` for: the `with_total=true`
  `COUNT(id)` shape; the k6 shape (`status=doing`, limit 20) at OFFSET
  0/1000/10000/40000/100000; and the Todo FE shape (no status, limit 200,
  OFFSET 0). If a non-loadtest user with task rows exists, it also measures both
  shapes for the smallest such user to expose any global `status` index scan.
  The SQL contains only `SELECT`/`EXPLAIN`/`SHOW` statements.
- It changes no DB/index/app/replicas/pool/guard/PVC/Secret/ConfigMap data and
  makes no traffic. Before any live sync, stop for the UI check (Rancher
  `todo-app` Job/logs, Argo `loadtest`, Grafana DB/p95). After copying Job logs
  to evidence, disarm and prune the db-lab Job separately; keep the PVC,
  Secrets, existing ConfigMaps and the `mysql-lab-observers` allowlist (with
  its `db-lab` selector) untouched. Step04 measurement and decision (no
  DB/app/index change; no re-baseline needed) are recorded in the lab
  evidence (`docs` repo).

## Safe activation / UI stops — future, separate approvals

No command here is permission to execute. Show exact source diff before commit;
push/PR/merge, each live change, seed and each baseline need later approvals.
Application discovery by root may add manual-app tiles after merge, but neither
new app auto-syncs. No change to the current todo-app `valueFiles` is included.

| Phase | Open BEFORE action | Expected AFTER / gate |
| --- | --- | --- |
| Credentials/account | Rancher Secrets metadata `todo-app`/`loadtest`, never values | Only approved new names/users; existing credentials unchanged; no traffic |
| Telemetry | Argo mysql-lab-monitoring Tree/Diff; Rancher todo-app; Grafana Prometheus Explore | exporter up/mysql_up/two collectors=1 for >=3 fresh scrapes; TLS positive/negative and grant tests; no app rollout |
| Pool activation | Argo todo-app Diff, Rancher backend workloads, Grafana DB/memory | Explicitly add values-step03.yaml via Git; only three backend Deployment env specs change; all3 Ready, stable before load |
| Storage | Argo loadtest Diff; Rancher loadtest PVC; master disk panel | `results.enabled=true` through reviewed Git values; distinct PVC Bound to master, Retain; no Jobs |
| Seed | Argo loadtest + Rancher todo-app Job/log; infra DB memory/disk | Enable seed ONLY through reviewed Git values; count/ownership/skip verified; disarm after exporting evidence |
| UI/safety probe, then Baseline1 / 2 separately | Grafana k6 Prometheus exact Test ID + all-hop CPU/RAM/throttle, ingress RPS/error/p95, DB connections/CPU, replicas; Rancher loadtest logs; control-plane panels | Probe data actually visible and user reviewed; then exact approved baseline run/config; new runId/jobName; fixed3 replicas; no automatic follow-on run |
| Export | Argo loadtest/Rancher loadtest | Disarm Jobs, enable read-only results reader via Git after approval; copy evidence, disable reader; retain PVC/data |

Operational activation is via Git: reviewed additional values file or Application
Helm values selecting **one** action, then explicit manual sync. Do not set transient
Argo parameters behind root-app self-heal, `kubectl apply` a generated Job, use
`PostSync`/`BeforeHookCreation`, or re-sync after TTL to make an old run green.
Before a run, configRevision identifies the reviewed script/config commit;
also record the exact Application/source revision, images/imageIDs and SHA256 of
script/values separately. Never overwrite results: each run creates a unique
directory, refusing an existing one. No parallel runs, no writes/deep-page variants
between the two baseline controls. Retain dataset after run1 for run2.

Master placement is **conditional**, not accepted yet. Preflight 07/12/2026
12:53 ICT: 2 CPU, 20m peak sampled CPU0.261 core, minimum MemAvailable4104MiB;
master also runs ingress and the control plane. Proposed k6 request200m/256Mi,
limit1CPU/1Gi. Monitor generator throttle/drops, control-plane latency/CPU and
ingress separately. Etcd target was DOWN/connection refused: resolve its
telemetry or approve a documented substitute before accepting this placement.
No cloud/node provisioning is included. If generator saturates, report partial
capacity/INVALID as appropriate, do not raise its budget mid-run.

## Measurement protocol

Path: k6 → internal ingress ClusterIP → Tyk → task; every list includes auth RPC
(token parsing, not necessarily a DB query), task COUNT+OFFSET, and user RPC/SQL
enrichment. CPU-low task does not establish a SQL or auth bottleneck. Existing
AlwaysSample OTel traces/log shipping/Tempo are part of this fixed configuration;
watch their overhead/worker3 memory, do not change sampling mid-baseline.

Profile: 10/s warmup60s, ramp60s between 50/100/200/400, each main plateau120s,
then ramp to0 over60s. `ramping-arrival-rate` offers iterations; one measured GET
per iteration, no sleep. 100 preallocated/300 max VUs; drops mean offered != achieved.
Pages1..3, limit20, statusdoing. This is a shallow-page/warm-cache workload, not
a deep-offset test. Setup login + first-list verification are excluded from
custom list metrics. Token field is **expire_in**, not expired_in.

- k6 stores timestamped NDJSON, custom phase-tagged duration/error/started/completed
  and scenario start epoch, summary and **original exit code**. JSON is retained
  alongside remote write; a run requires receiver/UI readiness as described above.
  `setup_data` (bearer token) is removed from `summary.json`, and the supervisor
  never prints the summary to container logs.
- Run `summarize-run.py` on a copied run directory. Distributions are exact
  dispatch cohorts per plateau; achieved RPS counts completions inside that
  plateau's half-open wall-clock window. A request crossing a boundary retains
  its dispatch phase for percentile/error; its completion counts in the next
  throughput window. Ramps never pollute plateau percentiles. Drops are assigned
  by their actual event timestamps. Partial windows are marked, not extrapolated.
- `collect-metrics.ps1` exports full Prometheus query_range responses, queries,
  window/config/time, step30s. CPU/throttle rates use rolling2m, not instantaneous
  values; range queries cannot create resolution above scrape30s. Preserve raw
  NGF counters. They cover the shared data plane and cannot isolate the k6 cohort.
- For each plateau attach offered/achieved/dropped, p95/p99/contract error,
  auth/user/task/Tyk/NGF/generator CPU/RAM/throttle, DB CPU/connections/max,
  replica/Ready counts, node memory/disk and control-plane status. Record missing
  signals explicitly. Global SQL metrics cannot prove query latency or pool wait.
- `VALID/INVALID` is a human-reviewed measurement gate, separate from SLO.
  Nonzero threshold exit99 may be VALID/FAIL-SLO; setup/script/token/image failure,
  missing required telemetry, changing replicas/config or corrupt evidence makes
  it INVALID. Safety-stopped runs are partial; never call unattempted plateaus PASS.
  The summarizer deliberately never emits overall VALID based on k6 alone.

Results PVC is **not a disk quota**, not HA/backup, and retains files after TTL.
K6 filesystem output adds master I/O overhead; keep it identical across controls,
watch free disk. Mount/read it only through the optional GitOps reader AFTER run,
then use read-only `kubectl cp` to `.amp/in/artifacts/` (exclude from Git).
Emergency deletion may lose unflushed samples/summary/exit file; preserve actual
container termination code and label incomplete evidence. No fabricated report.

Before the next run, disarm export in Git and sync without pruning retained Jobs
or the PVC. Delete only the disposable reader, require its deletion to complete,
then query the watchdog's raw resource selector (90s window) until no reader samples remain.
Run the read-only safety preflight **after** this cleanup, not while the reader
is still alive. KSM inventory can drop the deleted reader before its cAdvisor
samples age out; a successful preflight before deletion does not cover that gap.
Do not bypass missing inventory/OOM checks or treat the startup30s delay as proof
that cleanup has settled. Timeout or a dirty snapshot means hold, not run.

## Stop conditions — agree before execution

Stop load immediately on node NotReady/MemoryPressure/DiskPressure/PIDPressure,
any OOM, infra MemAvailable<1GiB or disk free<10GiB, DB CPU>80% of its1-core limit
or connections>80% SQL max. Also stop if p95>2s or error>5% lasts2m, Pending>2m,
unexpected Argo OutOfSync/Degraded. Proposed EXTRA master guards (not yet approved):
MemAvailable<2GiB, disk free<10GiB, busy CPU>1.5 of2 cores for60s, API GET/LIST
p99>500ms for60s. Missing/stale safety telemetry means stop/hold, not zero.
Evaluate with an operator at the dashboard throughout seed/load; the k6 watchdog
automates only the subset specified above, including stricter sampled DB CPU.
It does not replace these sustained/manual rules. 2m rolling CPU can miss spikes.
Do not execute the 400 plateau merely because it is in the script.

Emergency stop is deletion of the **current exact Job** after its stop conditions
are approved; no Secret/PVC deletion, no scaling or DB changes. Record time/reason,
last good metrics, termination/exit state and partial evidence, then notify user.
Manual Application prevents automatic recreation; disarm Git before any later sync.

## Local validation / limits

Python3 + PyYAML + Helm; optional verified k6 v0.54.0 executable in `K6_BIN`:
`python -m unittest discover -s apps/loadtest/tests -v`.
Tests use only localhost fixture HTTP and rendered YAML; no kubeconfig.
PowerShell AST/WhatIf/approval guard checks do not create any Secret/user.
MySQL transaction/grant/TLS/negative controls are still **runtime gates**:
Docker daemon was unavailable; no local DB seed integration is claimed.
Linux images, CNI enforcement, ServiceMonitor reachability, PVC ownership,
effective pools and real DB collector behavior are not proven by local render.

## Official sources

- https://grafana.com/docs/k6/latest/using-k6/scenarios/executors/ramping-arrival-rate/
- https://grafana.com/docs/k6/latest/results-output/real-time/json/
- https://grafana.com/docs/k6/latest/results-output/real-time/prometheus-remote-write/
- https://prometheus.io/docs/prometheus/latest/querying/functions/#timestamp
- https://prometheus-operator.dev/docs/api-reference/api/#monitoring.coreos.com/v1.PrometheusSpec
- https://grafana.com/docs/k6/latest/using-k6/thresholds/
- https://dev.mysql.com/doc/refman/8.4/en/create-temporary-table.html
- https://dev.mysql.com/doc/refman/8.4/en/constraint-invalid-data.html
- https://dev.mysql.com/doc/refman/8.4/en/locking-functions.html
- https://dev.mysql.com/doc/refman/8.4/en/using-encrypted-connections.html
- https://kubernetes.io/docs/concepts/workloads/controllers/job/
- https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/
- https://github.com/rancher/local-path-provisioner#cons
