# OCI Gateway API cutover

**OCI public traffic moved to NGF on 24 December 2026.** Kubernetes [retired ingress-nginx on 24 March 2026](https://kubernetes.io/blog/2026/03/30/kubernetes-v1-36-sneak-peek/#ingress-nginx-retirement). Existing installs no longer receive releases, bug fixes or security patches. OCI uses [Gateway API](https://gateway-api.sigs.k8s.io/docs/introduction/) Standard v1.7.0 with [NGINX Gateway Fabric (NGF) v2.9.2](https://github.com/nginx/nginx-gateway-fabric/tree/v2.9.2#technical-specifications). The old controller remains without hostPorts for rollback; the disarmed load-test configuration has not moved.

**Observed interruption:** ingress-nginx stopped accepting new connections on the master before its terminating pod released hostPorts 80/443. Public TCP probes failed around 12:20–12:21 ICT while the NGF pod was Pending with `didn't have free ports`. The public smoke checks passed again at 12:24 ICT; the exact downtime was not measured. The old Helm revision 5 timed out even though its DaemonSet eventually converged. Confirm public probes and the generated NGF DaemonSet independently of Helm release status. The recorded rollback point is ingress-nginx revision 4.

Ansible owns the Standard CRDs, shared `nginx-gateway/gateway`, management routes, certificates and `ReferenceGrant`s. Helm owns NGF and its `GatewayClass`, using the values in this directory. Argo owns Todo's `HTTPRoute` and the disarmed load-test chart. `IngressClass/nginx` and `GatewayClass/nginx` are distinct kinds.

| Traffic | Gateway API behavior |
| --- | --- |
| Todo HTTP or internal k6 | `/` → `todo-fe:80`; `/auth`, `/user`, `/tasks` → Tyk `gateway:8080`, with paths unchanged at NGF |
| Argo CD, Grafana, Rancher HTTP | Exact host match → 308 to HTTPS on the same hostname; no catch-all redirect |
| Argo CD, Grafana, Rancher HTTPS | Per-host TLS termination → HTTP service port 80; self-signed leaves for Argo CD/Grafana; existing Rancher CA signs a new leaf |

## Rollout gates

Stop before each change and wait for the operator to confirm UI readiness; wait for their review before the next change. Keep k6 disarmed. Capture the Helm revisions, old Ingresses, current Argo health, available node memory, and the existing Rancher CA fingerprint before making changes. Do not export private keys. Confirm no active load Jobs and no existing Gateway API CRD ownership conflict.

1. Install Standard CRDs via `ansible-playbook playbooks/gateway-setup.yml --tags gateway-crds` from OCI `ansible/`. Confirm `Established`. Check the Prometheus Operator `ServiceMonitor` CRD before installing NGF. For fresh clusters that bootstrap NGF before monitoring, use `--set nginx.serviceMonitor.enable=false` and reapply without that override after the CRD exists.
2. Install the controller in parallel. Use the base and parallel values below. Run `gateway-setup.yml --tags gateway-routes` separately to create the Gateway and management routes without touching the existing Ingresses or upgrading Rancher. Commit and merge the Todo route only after the CRDs exist; `todo-app` auto-syncs and the chart temporarily renders both routes by default. On a fresh bootstrap omit the parallel values and set `ingress.enabled: false` for Todo when no ingress-nginx exists.
3. Keep public `80/443` on ingress-nginx. Verify the new DaemonSet on the expected nodes, Gateway `Accepted/Programmed`, and each route `Accepted/ResolvedRefs`. Test the private node host ports `8080/8443` from an approved source inside the VCN and test in-cluster `gateway-nginx` separately. For workstation UI checks, use an approved Service port-forward with the original Host/SNI. Do not open new public firewall ports. The parallel redirect deliberately advertises production port 443: test its `Location` without following, then map the unchanged hostname and port to the parallel TLS endpoint for the HTTPS test. Check Todo FE and APIs, Argo/Grafana login, and Rancher `/ping`, agent connectivity, WebSocket and the original CA trust. In Grafana Explore/Prometheus Targets, confirm the `gateway-nginx-metrics` endpoints are UP and request/connection counters respond to smoke traffic. k6 reports its own latency and error metrics; NGF OSS request counts are gateway-wide and do not replace ingress per-route latency/status metrics.
4. In an approved maintenance window, free `80/443` by upgrading the **existing ingress-nginx release at its current chart version** with `--reuse-values --set controller.hostPort.enabled=false`, without uninstalling it. Then upgrade NGF with the base values only. This is not a zero-downtime handoff. Recheck public Todo HTTP and the three HTTPS UIs, TLS/redirects, Rancher agents, Ready pods and scrape targets. Sync the disarmed `loadtest` Application to use the NGF ClusterIP only after this passes; do not start a load Job.
5. Once the rollout and rollback window are approved, run the OCI `rancher-setup.yml` upgrade to `networkExposure.type=none`, checking that the Rancher CA, `Issuer/rancher`, and new leaf remain valid. Remove the temporary Todo ingress values and template via GitOps. Remove only the two Ansible-era management Ingresses, then uninstall the old ingress-nginx release. Do not delete the Rancher CA, Gateway API CRDs, or unrelated resources. Update the current-state docs from observed results.

Run the pinned Helm release command from the GitOps repo with an approved context. Drop the second `-f` at cutover; preserve the first one:

```sh
helm upgrade --install nginx-gateway-fabric oci://ghcr.io/nginx/charts/nginx-gateway-fabric \
  --version 2.9.2 --namespace nginx-gateway --create-namespace \
  -f platform/nginx-gateway-fabric/values.yaml \
  -f platform/nginx-gateway-fabric/values-parallel.yaml \
  --wait --timeout 5m
```

**Rollback before cleanup:** move NGF back to the parallel values first and confirm it has released `80/443`. Restore the recorded ingress-nginx Helm revision and verify public access. Keep the old Rancher/Todo/Argo/Grafana Ingresses through this window; if the load-test config was synced, revert it via Git/Argo before the next run. Stop if a gate fails; do not proceed to cleanup.
