# Optional Argo applications (parked)

These Application manifests are intentionally **outside** `argocd/applications/`
so the root app-of-apps does not create them. They were parked on 2026-12-15
because no dedicated MySQL VM/resource budget is available and the Applications
were showing `OutOfSync / Missing` (yellow) in Argo CD.

Nothing in `apps/loadtest/` or `apps/mysql-lab-monitoring/` was deleted. The
Helm charts, scripts, READMEs and evidence remain in Git for reuse when another
MySQL instance/VM is available.

## Re-enable

1. Review the chart and prerequisites in:
   - `apps/loadtest/README.md`
   - `apps/mysql-lab-monitoring/README.md`
2. Recreate the required credentials (OCI Vault/ExternalSecret is preferred;
   the local create-only Secret exception needs explicit approval).
3. Move the manifest back:
   ```bash
   git mv argocd/optional-apps/loadtest.yaml argocd/applications/loadtest.yaml
   git mv argocd/optional-apps/mysql-lab-monitoring.yaml argocd/applications/mysql-lab-monitoring.yaml
   ```
4. Commit/push and let `root-app` sync. Both Applications are manual-sync
   (`automated` absent), so creating them does not start a Job/exporter.
5. Sync only after the normal UI stop and credential/telemetry gates are met.

The manifests still target `main`; no image, Job default or chart behavior was
changed by parking them.
