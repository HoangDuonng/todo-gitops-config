# SOURCE ONLY until separately approved. No auto-invocation from Helm/Argo.
# Never run with Start-Transcript, Set-PSDebug, HTTP debug or command tracing.
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [Parameter(Mandatory = $true)][string]$Kubeconfig,
    [Parameter(Mandatory = $true)]
    [ValidateSet('ApiSecret', 'DbSecrets', 'ExporterUser', 'SeedUser', 'RegisterUser')]
    [string]$Action,
    [switch]$ApprovedLive,
    # Registration must use an approved kubectl port-forward to ingress.
    [string]$BaseUrl = 'http://127.0.0.1:18080'
)
$ErrorActionPreference = 'Stop'
if (-not $ApprovedLive) { throw 'No live approval flag: no cluster/API operation performed.' }
if (-not $PSCmdlet.ShouldProcess("Todo lab ($Action)", 'Change credentials/account state')) { return }
$common = @('--kubeconfig', $Kubeconfig)

function Read-Secret([string]$Namespace, [string]$Name) {
    $raw = & kubectl @common -n $Namespace get secret $Name --ignore-not-found -o json 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect credential Secret; inspect connectivity before retrying.' }
    if ($raw) { return ($raw | ConvertFrom-Json) }
    return $null
}

function New-RandomHex([int]$Bytes) {
    $buffer = New-Object byte[] $Bytes
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer); return [BitConverter]::ToString($buffer).Replace('-', '').ToLowerInvariant() }
    finally { $rng.Dispose(); [Array]::Clear($buffer, 0, $buffer.Length) }
}

function Create-OnlySecret([string]$Namespace, [string]$Name, [hashtable]$Data) {
    $manifest = @{apiVersion='v1'; kind='Secret'; type='Opaque';
        metadata=@{namespace=$Namespace; name=$Name}; stringData=$Data}
    $manifest | ConvertTo-Json -Depth 5 -Compress | & kubectl @common create -f - 1>$null 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'Secret create outcome must be inspected before retrying; no overwrite attempted.' }
    Write-Output "Created $Namespace/$Name (values withheld)."
}

function Invoke-AdminSql([string]$Sql) {
    # Root remains inside mysql-0. Only approved administrative provisioning uses
    # its local socket; neither seed, k6 nor exporter receives root/app credentials.
    $output = $Sql | & kubectl @common -n todo-app exec -i mysql-0 -- sh -c 'MYSQL_PWD=$MYSQL_ROOT_PASSWORD mysql --protocol=SOCKET --user=root --batch --skip-column-names' 2>$null
    if ($LASTEXITCODE -ne 0) { throw 'DB admin operation failed/unknown; output withheld. Inspect state, do not blindly retry.' }
    return $output
}

switch ($Action) {
    'ApiSecret' {
        if (Read-Secret loadtest loadtest-credentials) { Write-Output 'Existing API Secret retained; not rotated.'; return }
        # Application contract: 8..30 characters. This is a separate 96-bit password.
        Create-OnlySecret loadtest loadtest-credentials @{password=(New-RandomHex 12)}
    }
    'DbSecrets' {
        foreach ($name in @('mysql-lab-exporter', 'loadtest-seed-db')) {
            if (Read-Secret todo-app $name) { Write-Output "Existing $name retained; not rotated."; continue }
            $password = New-RandomHex 32
            if ($name -eq 'mysql-lab-exporter') {
                $config = "[client]`nhost=mysql.todo-app.svc.cluster.local`nport=3306`nuser=lab_exporter`npassword=$password`ntls=true`ntls-min-version=TLSv1.2`nssl-ca=/etc/mysql-ca/ca.crt`ntls-server-name=mysql.todo-app.svc.cluster.local`n"
            } else {
                $config = "[client]`nhost=mysql.todo-app.svc.cluster.local`nport=3306`nuser=lab_seed`npassword=$password`nssl-mode=VERIFY_IDENTITY`nssl-ca=/etc/mysql-ca/ca.crt`n"
            }
            Create-OnlySecret todo-app $name @{'my.cnf'=$config}
            Remove-Variable password,config
        }
    }
    { $_ -in @('ExporterUser', 'SeedUser') } {
        $exporter = $Action -eq 'ExporterUser'
        $user = if ($exporter) { 'lab_exporter' } else { 'lab_seed' }
        $name = if ($exporter) { 'mysql-lab-exporter' } else { 'loadtest-seed-db' }
        $secret = Read-Secret todo-app $name
        if (-not $secret) { throw 'Provision the separate DB Secret first.' }
        $config = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($secret.data.'my.cnf'))
        $match = [regex]::Match($config, '(?m)^password=([0-9a-f]{64})\r?$')
        if (-not $match.Success) { throw 'Unexpected DB credential format; no SQL issued.' }
        $password = $match.Groups[1].Value
        $exists = Invoke-AdminSql "SELECT COUNT(*) FROM mysql.user WHERE User='$user';"
        if ([int]($exists | Select-Object -Last 1) -ne 0) {
            throw 'Account already exists. Verify credentials/grants/TLS; do not reset, re-grant or rotate automatically.'
        }
        if ($exporter) {
            # USAGE only: no PROCESS, REPLICATION CLIENT, global SELECT or GRANT.
            $sql = "CREATE USER 'lab_exporter'@'%' IDENTIFIED BY '$password' REQUIRE SSL WITH MAX_USER_CONNECTIONS 4;"
        } else {
            $sql = @"
CREATE USER 'lab_seed'@'%' IDENTIFIED BY '$password' REQUIRE SSL WITH MAX_USER_CONNECTIONS 1;
GRANT SELECT (user_id,email) ON ``todo-auth``.auths TO 'lab_seed'@'%';
GRANT SELECT (id) ON ``todo-user``.users TO 'lab_seed'@'%';
GRANT SELECT,INSERT ON ``todo-task``.tasks TO 'lab_seed'@'%';
GRANT CREATE TEMPORARY TABLES ON ``todo-task``.* TO 'lab_seed'@'%';
"@
        }
        Invoke-AdminSql $sql | Out-Null
        Remove-Variable secret,config,match,password,sql
        Write-Output "Provisioned $user; TLS/grant/collector verification still required."
    }
    'RegisterUser' {
        $uri = [uri]$BaseUrl
        if ($uri.Scheme -ne 'http' -or $uri.Host -ne '127.0.0.1' -or $uri.AbsolutePath -ne '/') {
            throw 'Use a local ingress port-forward, not plaintext credentials over the public network.'
        }
        $secret = Read-Secret loadtest loadtest-credentials
        if (-not $secret) { throw 'API Secret is missing.' }
        $password = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($secret.data.password))
        $body = @{first_name='Load'; last_name='Test'; email='loadtest@example.com'; password=$password} | ConvertTo-Json -Compress
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$BaseUrl/auth/v1/register" -ContentType 'application/json' -Body $body
            if ($response.StatusCode -ne 200) { throw 'Unexpected registration status.' }
        } catch {
            # Only the exact duplicate-email contract may continue to login.
            $duplicate = $false
            try {
                $errorBody = $_.ErrorDetails.Message | ConvertFrom-Json
                $duplicate = ([int]$_.Exception.Response.StatusCode -eq 400 -and $errorBody.message -eq 'email has existed')
            } catch { }
            if (-not $duplicate) { throw 'Registration failed (response withheld); do not treat transport/server errors as an existing user.' }
        }
        $loginBody = @{email='loadtest@example.com'; password=$password} | ConvertTo-Json -Compress
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "$BaseUrl/auth/v1/authenticate" -ContentType 'application/json' -Body $loginBody
            $token = ($response.Content | ConvertFrom-Json).data.access_token.token
            if ($response.StatusCode -ne 200 -or -not $token) { throw 'Login contract failed.' }
        } catch { throw 'Login failed (response/token withheld); do not seed or start load.' }
        Remove-Variable secret,password,body,loginBody,response,token
        Write-Output 'API account login verified; token/credential withheld. No seed/load performed.'
    }
}
