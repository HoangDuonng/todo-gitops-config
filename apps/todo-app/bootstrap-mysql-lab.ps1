# One-time, create-only exception for this temporary DB without provisioning
# new OCI Vault resources. No secret values go to disk, arguments, Git or stdout.
[CmdletBinding()]
param([Parameter(Mandatory = $true)][string]$Kubeconfig)
$ErrorActionPreference = 'Stop'
$common = @('--kubeconfig', $Kubeconfig, '--namespace', 'todo-app')
$existing = & kubectl @common get secret mysql-lab-credentials --ignore-not-found -o name
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect existing lab Secret.' }
if ($existing) {
    Write-Output 'Existing lab Secret retained; no password rotation performed.'
    return
}
$pvc = & kubectl @common get pvc mysql-pvc --ignore-not-found -o name
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect lab PVC.' }
if ($pvc) { throw 'PVC already exists but Secret is missing. Recover the original Secret; do not regenerate passwords.' }
$pvs = & kubectl @common get pv -o json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect retained lab volumes.' }
if ($pvs.items | Where-Object { $_.spec.storageClassName -eq 'mysql-lab-retain' }) {
    throw 'A retained lab PV exists. Recover its original credentials before reusing it.'
}
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $root = New-Object byte[] 32
    $app = New-Object byte[] 32
    $rng.GetBytes($root)
    $rng.GetBytes($app)
    $secret = @{
        apiVersion = 'v1'; kind = 'Secret'; type = 'Opaque'
        metadata = @{name = 'mysql-lab-credentials'; namespace = 'todo-app'}
        stringData = @{
            MYSQL_USERNAME = 'todo_lab'
            MYSQL_ROOT_PASSWORD = [BitConverter]::ToString($root).Replace('-', '').ToLowerInvariant()
            MYSQL_PASSWORD = [BitConverter]::ToString($app).Replace('-', '').ToLowerInvariant()
        }
    }
    $secret | ConvertTo-Json -Depth 5 -Compress | & kubectl @common create -f -
    if ($LASTEXITCODE -ne 0) { throw 'Secret creation failed; inspect state before retrying.' }
} finally {
    $rng.Dispose()
    Remove-Variable secret,root,app -ErrorAction SilentlyContinue
}
