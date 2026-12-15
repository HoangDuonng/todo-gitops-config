# OCI Vault + External Secrets — setup cho cụm Todo OCI

> **Tài liệu lịch sử, không phải runbook cho lab hiện tại.** Bản gốc ngày 02/12/2026 được giữ khi hợp nhất file Mac ngày 15/12/2026 vì source vẫn tham chiếu đường dẫn này. Lab đã chuyển sang MySQL lab và credential riêng sau khi OCI trial hết; không làm lại các bước tạo Vault/key/Secret, đổi store hoặc rollout bên dưới để tiếp tục Step03. Đọc [checkpoint hiện hành](https://github.com/HoangDuonng/docs/blob/main/todo/scalability-lab/evidence/STEP03-PAUSE-MAC-20261215.md), rồi verify live và xin duyệt riêng trước mọi thay đổi.

_2026-12-02. Thay thế `gcpsm` ClusterSecretStore (còn sót từ cụm GCP) bằng OCI Vault, xác thực bằng **InstancePrincipal** — chuẩn OCI, không lưu private key trong cluster._

---

## 1. Tại sao đổi

`apps/todo-app/templates/secret-store.yaml` trước đây là:

```yaml
provider:
  gcpsm:
    projectID: "todo-devops-500719"
```

Commit `abe2c57` đã xoá phần `auth.workloadIdentity`, nên ESO trên cụm OCI **không có credential GCP nào** → `ClusterSecretStore` invalid → `ExternalSecret/app-secrets` đỏ → pods thiếu secret.

Đồng thời commit `b269d22` thêm env `MYSQL_USERNAME` lấy từ `app-secrets`, nhưng `ExternalSecret` trước đó chỉ có `MYSQL_ROOT_PASSWORD` + `JWT_SECRET`. Bản sửa dưới đây bổ sung cả key thứ 3.

---

## 2. Những gì đã đổi trong repo này

- `apps/todo-app/templates/secret-store.yaml`: đổi `gcp-secret-store` + `gcpsm` → `oci-vault-secret-store` + `oracle`, `principalType: InstancePrincipal`; `vault`/`region` lấy từ values.
- `apps/todo-app/templates/external-secret.yaml`: trỏ tới store mới, bổ sung `MYSQL_USERNAME`, remote key lấy từ values.
- `apps/todo-app/values.yaml`: thêm block `oci:` gồm region, vault OCID và **tên** 3 secret. Không có giá trị secret nào trong git.
- `docs/OCI_VAULT_SETUP.md`: file này — hướng dẫn setup phía OCI.

**Không** đưa OCID user/fingerprint/private key hay password vào git. InstancePrincipal dùng danh tính của chính VM.

---

## 3. Việc cần làm trên OCI (ngoài git)

### 3.1. Tạo Vault và master key

Nếu chưa có: OCI Console → **Security → Vault** → Create Vault (type: Default), rồi Create Master Encryption Key trong vault đó. Lưu lại:

- `VAULT_OCID`
- `KEY_OCID`
- `COMPARTMENT_OCID` / tên compartment chứa VM và vault

### 3.2. Tạo 3 secret trong Vault

Tên mặc định khớp `values.yaml` (có thể đổi tên ở đó nếu bạn dùng tên khác):

- `mysql-root-password-dev`: giá trị `mysql_admin_password` trong `terraform.tfvars` (cũng là MySQL admin password).
- `mysql-username-dev`: giá trị `mysql_admin_username` (mặc định `todouser`) — đúng cái app dùng trong DSN.
- `jwt-secret-dev`: chuỗi random, tạo bằng `openssl rand -base64 32`.

Ví dụ tạo bằng OCI CLI (chạy locally, **đừng paste giá trị thật vào chat/git**):

```bash
oci vault secret create-base64 \
  --compartment-id <COMPARTMENT_OCID> \
  --vault-id <VAULT_OCID> \
  --key-id <KEY_OCID> \
  --secret-name mysql-root-password-dev \
  --secret-content-content "$(printf '%s' '<password>' | base64 | tr -d '\n')"

oci vault secret create-base64 \
  --compartment-id <COMPARTMENT_OCID> \
  --vault-id <VAULT_OCID> \
  --key-id <KEY_OCID> \
  --secret-name mysql-username-dev \
  --secret-content-content "$(printf '%s' '<username>' | base64 | tr -d '\n')"

oci vault secret create-base64 \
  --compartment-id <COMPARTMENT_OCID> \
  --vault-id <VAULT_OCID> \
  --key-id <KEY_OCID> \
  --secret-name jwt-secret-dev \
  --secret-content-content "$(openssl rand -base64 32 | tr -d '\n' | base64 | tr -d '\n')"
```

> Secret value được base64 2 lần ở lệnh JWT là do `openssl rand` đã trả base64; nếu bạn muốn plain random thì dùng `printf '%s' "$(openssl rand -hex 32)" | base64`. Cái quan trọng là `--secret-content-content` phải là base64 của nội dung bạn muốn.

### 3.3. Dynamic group cho 5 VM

Identity → Domains → Dynamic groups → Create:

Tốt nhất là gán tag cho 5 instance rồi lọc theo tag, hoặc liệt kê OCID. Ví dụ theo compartment (đơn giản nhưng rộng hơn):

```
ANY {instance.compartment.id = '<COMPARTMENT_OCID>'}
```

Ưu tiên hơn (least privilege) — liệt kê 5 instance:

```
ANY {
  instance.id = '<master-ocid>',
  instance.id = '<infra-ocid>',
  instance.id = '<worker1-ocid>',
  instance.id = '<worker2-ocid>',
  instance.id = '<worker3-ocid>'
}
```

> Lưu ý: ESO pods chạy trên worker/infra (xem `kubectl get pods -n external-secrets -o wide`), nên các node đó phải nằm trong dynamic group.

### 3.4. IAM policy (least privilege)

Identity → Policies → Create policy trong compartment chứa vault:

```
Allow dynamic-group <DG_NAME> to read vaults in compartment <COMPARTMENT_NAME> where target.vault.id = '<VAULT_OCID>'
Allow dynamic-group <DG_NAME> to read secret-family in compartment <COMPARTMENT_NAME> where any {
  target.secret.name = 'mysql-root-password-dev',
  target.secret.name = 'mysql-username-dev',
  target.secret.name = 'jwt-secret-dev'
}
```

`secret-family` là aggregate resource-type gồm `secrets`, `secret-versions`, `secret-bundles` — đủ cho ESO đọc bundle (theo Oracle policy reference). Nếu cần siết hơn nữa dùng `read secret-bundles` + `read secrets` + `read secret-versions` riêng.

### 3.5. Điền Vault OCID vào values.yaml

Sửa `apps/todo-app/values.yaml`:

```yaml
oci:
  region: "ap-singapore-1"
  vault:
    ocid: "<VAULT_OCID>"          # thay REPLACE_WITH_VAULT_OCID
    secrets:
      mysqlRootPassword: "mysql-root-password-dev"
      jwtSecret: "jwt-secret-dev"
      mysqlUsername: "mysql-username-dev"
```

OCID là identifier, không phải secret value; được phép commit. Tên secret cũng vậy.

---

## 4. Thứ tự apply / sync (quan trọng vì Argo auto-prune)

1. Làm xong mục 3 (Vault, 3 secret, dynamic group, policy).
2. Điền `<VAULT_OCID>` vào `values.yaml`, commit/push repo này.
3. Argo `todo-app` tự sync. `ClusterSecretStore oci-vault-secret-store` được tạo, cái cũ `gcp-secret-store` bị prune.
4. `ExternalSecret app-secrets` được **update in-place** (giữ nguyên tên) → `Secret/app-secrets` không bị xoá (`creationPolicy: Owner` vẫn giữ owner reference).
5. Secret đổi không tự restart các Pod `auth/user/task`. Nếu ứng dụng nhận Secret qua biến môi trường, Pod đang chạy không tự nhận giá trị mới; cần một rollout được duyệt riêng. Không rollout trong baseline. Xem [Kubernetes: Secret qua biến môi trường](https://kubernetes.io/docs/tasks/inject-data-application/distribute-credentials-secure/#define-container-environment-variables-using-secret-data).

Nếu bạn đổi tên ExternalSecret, Secret cũ sẽ bị garbage collect — giữ nguyên tên `app-secrets` là an toàn nhất.

---

## 5. Kiểm tra

```bash
kubectl get clustersecretstore oci-vault-secret-store
kubectl -n todo-app get externalsecret app-secrets -o yaml | grep -A8 '^status:'
kubectl -n todo-app get secret app-secrets
kubectl -n todo-app get secret app-secrets \
  -o jsonpath='{.data.MYSQL_USERNAME}' | base64 -d; echo
kubectl -n todo-app rollout status deploy/auth-service
```

Expected:
- `ClusterSecretStore`: `Status: Valid`, `SecretStoreController: Valid`
- `ExternalSecret`: `Ready=True`, reason `SecretSynced`
- Secret `app-secrets` có 3 key: `MYSQL_ROOT_PASSWORD`, `JWT_SECRET`, `MYSQL_USERNAME`

Nếu store vẫn `Invalid`, xem condition message — thường là:
- VM chưa vào dynamic group / policy chưa đúng → `You are not authorized` / `not allowed`
- Vault OCID hoặc region sai
- Tên secret trong Vault không khớp `values.yaml`

---

## 6. Ghi chú vận hành

- **Rotation**: đổi secret trong OCI Vault → ESO tự sync sau `refreshInterval: 1h`; pods cần restart để đọc giá trị mới (không tự reload).
- **Không commit giá trị secret**: mọi password/JWT chỉ nằm ở OCI Vault. Repo này chỉ giữ OCID + tên secret.
- Nếu sau này chuyển sang OKE, đổi `principalType: Workload` và dùng workload identity thay vì InstancePrincipal (ESO docs có hướng dẫn).
- `gitops.password: ""` trong `values.yaml` là chỗ để điền GitHub PAT nếu Argo cần kéo repo private — hiện repo public nên để trống.
