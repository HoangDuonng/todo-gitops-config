# Temporary MySQL lab fallback

This is **not** a restore of OCI MySQL. Keep the suspended DB and its backups.
No OCI resources, billing or Terraform state are changed. All measurements made
with this DB need a new baseline and cannot be compared as OCI MySQL capacity.

## Reproduce in the existing cluster

Prerequisites: cert-manager v1 API/controllers; local-path provisioner; a node
labelled `workload=infrastructure`; capacity for another 500m CPU / 1Gi request,
1 CPU / 1536Mi limit, and at least 5Gi of data on the shared boot disk. The image
is MySQL 8.4 LTS pinned by multi-architecture manifest digest. Not for production.

1. Review Argo `todo-app`, Rancher `todo-app` Workloads/PVC and infra memory/disk
   in Grafana. Do not combine this rollout with resource-right-sizing/HPA/load.
2. From this directory run `./bootstrap-mysql-lab.ps1 -Kubeconfig <absolute-path>`.
   It creates only `todo-app/mysql-lab-credentials` with random 256-bit root/app
   passwords, never overwrites an existing Secret, and refuses new credentials
   against existing data. This is an explicit **temporary local-Secret exception**
   to avoid provisioning new OCI resources during the suspended-trial incident;
   a failed create-secret API call has not been established as evidence here.
   Keep credentials out of Git/docs/logs. Do not replace OCI-managed `app-secrets`.
   Securely back up this Secret separately if retaining the data beyond the lab.
3. Merge the DB-only change: the Argo app includes `values-mysql-lab.yaml` with
   `enabled:true,useForApp:false`. Argo provisions storage, a namespaced CA/leaf
   certificate and MySQL without changing existing backend pod specifications.
4. Wait for `mysql-lab-ca` and `mysql-lab-server` Certificates Ready, PVC Bound
   to infra, and StatefulSet `mysql` 1/1. Verify SQL/TLS and infra headroom.
5. Change only `mysql.useForApp:true` in `values-mysql-lab.yaml` via Git. Argo
   rolls auth/user/task; they connect to `mysql:3306` as `todo_lab`, **not root**,
   using `tls=true` and a CA-only Secret projection via `SSL_CERT_FILE`.
   The old `MYSQL_ROOT_PASSWORD` *environment-variable name* is retained for DSN
   compatibility, but its value comes from the **app** password key, never root.
6. Verify application migrations, registration/login and task CRUD through Tyk.
   Existing accounts/passwords are not restored. Register a fresh lab account.
   The task image's existing migrations also seed demo tasks; no 50k seed/load
   test is run by this fallback. Keep Step02 PR separate until recovery passes.

## Security, data ownership and trade-offs

- Root is restricted to localhost (`MYSQL_ROOT_HOST=localhost`, explicitly
  overriding the official image's `%` default). The app user has data/DDL rights
  **only on three Todo schemas**, no global/admin/GRANT privileges. DDL is needed
  because the existing images run golang-migrate at startup. A separate migration
  identity is preferable in production, but changing that architecture is outside
  this recovery. SQL initialization runs only on an empty datadir.
- Schema source of truth is the migrations **already packaged in the pinned app
  images**, not a second copy of `Todo/data.sql`. Init SQL only creates databases
  and grants. Do not edit init SQL expecting it to migrate an existing volume.
- `require_secure_transport=ON`, app user `REQUIRE SSL`, CA verification and DNS
  verification are mandatory. No `skip-verify` or plaintext fallback. The CA is
  bootstrapped by cert-manager in-cluster, not copied from an untrusted endpoint.
  Backends mount only `ca.crt`, not the server's private key.
- CA lasts one year, leaf 90 days. cert-manager renews Secrets, but MySQL needs
  `ALTER INSTANCE RELOAD TLS` or an approved restart after leaf renewal; changing
  CA also requires a coordinated client trust rollout/restart. This configuration
  is for a lab lasting days, **not a complete production certificate lifecycle**.
- ClusterIP only: no public 3306/NodePort/hostPort. Existing NetworkPolicies allow
  backend pods; the existing namespace-wide monitoring allow-rule also applies.
  That rule is not newly tightened here; do not claim backend-exclusive isolation.
- Dedicated `mysql-lab-retain` StorageClass leaves the default class unchanged.
  PVC/StorageClass carry `Prune=false,Delete=false`; data PV uses `Retain`.
  **Local-path 5Gi is not an enforced filesystem quota.** Monitor shared disk
  and keep at least 10Gi free; stop load if infra MemAvailable falls below 1Gi,
  disk free below 10Gi, or any MemoryPressure/DiskPressure/OOM appears.
- One replica, one local boot disk, no HA and **no tested backup/restore yet**.
  Retain protects against automatic deletion, not VM loss or disk corruption.

## Rollback / cleanup

Keep `useForApp:false` until DB verification succeeds. After cutover, reverting
only that flag points apps to the **still suspended** OCI endpoint; this restores
configuration, not availability. Prefer fixing the lab DB while preserving PVC
and credentials. Do not delete a PVC to fix initialization failures.

Removing the overlay/setting `enabled:false` removes the DB workload/certificates,
but PVC/class remain by design. Cleanup requires separate approval: export any
wanted synthetic data, confirm no consumers, remove workload via Git, then delete
the lab Secret/PVC and explicitly dispose of retained PV/data using the provisioner's
supported procedure. Never delete the OCI DB, OCI backups or unrelated PVCs.

## Sources

- https://hub.docker.com/_/mysql — initialization/env contract.
- https://github.com/docker-library/mysql/blob/master/8.4/docker-entrypoint.sh
- https://dev.mysql.com/doc/refman/8.4/en/using-encrypted-connections.html
- https://github.com/go-sql-driver/mysql/tree/v1.7.0#tls
- https://pkg.go.dev/crypto/x509#SystemCertPool — `SSL_CERT_FILE` on Linux.
- https://cert-manager.io/docs/configuration/selfsigned/#bootstrapping-ca-issuers
- https://cert-manager.io/docs/configuration/ca/#important-information
- https://kubernetes.io/docs/concepts/storage/persistent-volumes/#retain
- https://github.com/rancher/local-path-provisioner#cons
- https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/
