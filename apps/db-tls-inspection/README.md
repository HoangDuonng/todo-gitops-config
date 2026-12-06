# One-shot DB certificate inventory

Application: `argocd/platform-db-tls-inspection`. Resources: one NetworkPolicy
and one Job, both `monitoring/db-tls-inspector`. This is certificate inventory,
not an exporter, SQL login, authenticated CA acquisition or TLS trust verdict.

## Delivery and observation gates

- Publish only this app's files, independently of app resource-right-sizing.
- Root app auto-sync can create the child Application after an approved merge.
  The child deliberately has no automated sync; creating it does not run the Job.
- Before manual child sync, wait for the user to open Rancher, namespace
  `monitoring`, Jobs. Also open this Application's Argo tree/diff.
- Sync the whole child app, not a selected Job: NetworkPolicy wave -1 precedes
  Job wave 0. Wave ordering is not a measured network-enforcement test.
- The Job runs on infra with no Secret or service-account token, no capabilities,
  and only DB TCP3306 allowed by its policy. Pulling the image still needs node
  registry access. First execution/image compatibility remain unverified.
- Expect Pending → Running → Completed or Failed; inspect actual conditions,
  exit code and logs. Do not call Completed verified TLS. A failed run needs
  diagnosis before any rerun, not a permission/TLS bypass.
- Save public certificate evidence and pod status before TTL600s removes the
  completed Job/pod/logs. No private keys or credentials are requested or emitted.

## Reproduce through the source of truth

The shell program is embedded in `inspection.yaml` under the Job container's
`args`; it is not installed manually on a node. The Application manifest in
`argocd/applications/db-tls-inspection.yaml` points Argo at this directory.
Keep these files in Git and let Argo own them; do not also apply them through
Ansible or `kubectl apply`.

For a cluster already bootstrapped with the root Application, merge the reviewed
manifests, inspect the child Tree/Diff and obtain the observation approval above.
Then use the child application's Sync action, or an authenticated Argo CLI:

```sh
argocd app sync platform-db-tls-inspection
```

Do not sync the whole root tree recursively just to run this inspector. To read
the output while the Job/pod still exists, with the intended kubeconfig selected:

```sh
kubectl -n monitoring get job db-tls-inspector
kubectl -n monitoring get pods -l app=db-tls-inspector -o wide
kubectl -n monitoring logs job/db-tls-inspector -c inspect --timestamps
```

Save public logs before the TTL expires, outside the cluster. In Rancher, the
Pod's Containers tab is a status table, not the log viewer; open the container's
action menu to view logs. A completed container being not Ready is expected.
After TTL deletion, use previously saved evidence instead of rerunning the Job
solely to recover its old logs. Reruns need the gate below.

This manifest targets this lab's DB IP and infra node label. For another cluster,
review both the command's endpoint and NetworkPolicy CIDR, node labels, image
architecture and namespace before syncing. It is a reusable inventory procedure,
not a completed TLS trust configuration or exporter deployment.

## Rerun and cleanup

After TTL removes the Job, Argo can show it missing/OutOfSync. This is expected;
do not enable auto-sync/self-heal to make the display green. **Another manual
sync can recreate the Job** and needs a new observation/approval gate.

Cleanup is separate and requires approval after evidence/user review: remove
`argocd/applications/db-tls-inspection.yaml` from Git. Root prune then deletes
the child; its resource finalizer cascades to the owned NetworkPolicy and any
remaining Job. Remove `apps/db-tls-inspection` in the same approved cleanup.
Do not remove or sync unrelated app/resources. This Job creates no DB account,
Secret, IAM permission or DB configuration to roll back.
