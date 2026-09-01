[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ReleaseCandidateRoot,
    [Parameter(Mandatory = $true)][string]$RuntimeManifestPublicKeyPath,
    [Parameter(Mandatory = $true)][string]$CatalogPublicKeyPath,
    [string]$StarterModelKey = "qwen3.5:9b",
    [string]$ClientVersion,
    [string]$ApiVersion,
    [string]$WorkingRoot,
    [string]$EvidencePath,
    [ValidateRange(60, 7200)][int]$TimeoutSeconds = 3600,
    [ValidateRange(15, 300)][int]$StartupTimeoutSeconds = 120
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

# This smoke owns only the directory it creates under the caller's supplied
# root.  It intentionally leaves that durable evidence tree in place so a
# failed run can be inspected without touching any user-selected data.
$script:SmokeSecrets = @()
$script:SmokeRoot = $null
$script:ApiSecret = $null
$script:EvidencePathValidated = $false
$script:PublisherPython = $null
$script:Evidence = [ordered]@{
    schema = "jinx.windows-first-chat-smoke"
    schema_version = 1
    outcome = "running"
    starter_model = $StarterModelKey
    release_candidate_root = $null
    signed_inputs = $null
    source_runs = $null
    runtime_manifest = $null
    catalog = $null
    job_id = $null
    initial_bytes_done = 0
    paused_bytes_done = 0
    resumed = $false
    restarted = $false
    final_job_status = $null
    chat_reply_non_empty = $false
    durable_data_root = $null
    durable_model_root = $null
    error = $null
}

function Get-SecretValues {
    $names = @(
        "API_SHARED_SECRET",
        "JINX_SMOKE_SECRET",
        "TAURI_SIGNING_PRIVATE_KEY",
        "WINDOWS_CODESIGN_CERTIFICATE_PASSWORD",
        "WINDOWS_CODESIGN_CERTIFICATE_BASE64",
        "JINX_RUNTIME_MANIFEST_PRIVATE_KEY",
        "JINX_RUNTIME_MANIFEST_PUBLIC_KEY",
        "JINX_RUNTIME_MANIFEST_KEY_ID",
        "JINX_MODEL_CATALOG_PRIVATE_KEY",
        "JINX_MODEL_CATALOG_PUBLIC_KEY",
        "JINX_MODEL_CATALOG_KEY_ID",
        "JINX_UPDATE_PRIVATE_KEY",
        "JINX_UPDATE_PUBLIC_KEY",
        "JINX_UPDATE_KEY_ID",
        "GITHUB_TOKEN",
        "ACTIONS_RUNTIME_TOKEN"
    )
    $values = @(
        $script:SmokeSecrets
        foreach ($name in $names) {
            $value = [Environment]::GetEnvironmentVariable($name)
            if (-not [string]::IsNullOrEmpty($value)) { $value }
        }
    )
    @($values | Where-Object { -not [string]::IsNullOrEmpty($_) } | Sort-Object Length -Descending -Unique)
}

function Protect-Text {
    param([AllowNull()][string]$Text)
    $safe = if ($null -eq $Text) { "" } else { $Text }
    foreach ($secret in (Get-SecretValues)) {
        $safe = $safe.Replace($secret, "[redacted]")
    }
    $safe
}

function Write-Safe {
    param([string]$Message)
    Write-Host (Protect-Text $Message)
}

function Assert-RealPath {
    param([string]$Path, [string]$Description)
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    $current = $item
    while ($null -ne $current) {
        if (($current.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "$Description contains a reparse-point path component"
        }
        $current = $current.Parent
    }
    $item
}

function Assert-Directory {
    param([string]$Path, [string]$Description)
    $item = Assert-RealPath $Path $Description
    if (-not $item.PSIsContainer) {
        throw "$Description must be a real directory: $Path"
    }
    $item
}

function Assert-File {
    param([string]$Path, [string]$Description)
    $item = Assert-RealPath $Path $Description
    if ($item.PSIsContainer -or $item.Length -le 0) {
        throw "$Description must be a non-empty regular file: $Path"
    }
    $item
}

function Assert-EvidencePath {
    param([string]$Path, [System.IO.DirectoryInfo]$Root)
    try { $full = [IO.Path]::GetFullPath($Path) } catch { throw "smoke evidence path is invalid" }
    $prefix = $Root.FullName
    if (-not $prefix.EndsWith("\")) { $prefix += "\" }
    if (-not $full.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "smoke evidence must remain inside the isolated working root"
    }
    $parent = Split-Path -Parent $full
    if ([string]::IsNullOrWhiteSpace($parent) -or -not (Test-Path -LiteralPath $parent -PathType Container)) {
        throw "smoke evidence parent must already exist inside the isolated working root"
    }
    $null = Assert-Directory $parent "smoke evidence parent"
    $full
}

function Assert-Sha256 {
    param([System.IO.FileInfo]$File, [string]$Expected, [string]$Description)
    if ($Expected -notmatch "^[0-9a-fA-F]{64}$") {
        throw "$Description SHA-256 pin is invalid"
    }
    $actual = (Get-FileHash -LiteralPath $File.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Expected.ToLowerInvariant()) {
        throw "$Description SHA-256 does not match its verified pin"
    }
}

function Read-JsonFile {
    param([System.IO.FileInfo]$File, [string]$Description)
    try {
        Get-Content -Raw -LiteralPath $File.FullName | ConvertFrom-Json -Depth 100
    } catch {
        throw "$Description is not valid JSON"
    }
}

function Get-RequiredRecordValue {
    param([object]$Record, [string]$Property, [string]$Description)
    if ($null -eq $Record) {
        throw "$Description record is missing"
    }
    $field = $Record.PSObject.Properties[$Property]
    if ($null -eq $field -or [string]::IsNullOrWhiteSpace([string]$field.Value)) {
        throw "$Description is missing $Property"
    }
    $field.Value
}

function Assert-RecordIdentifier {
    param([object]$Record, [string]$Property, [string]$Description)
    $value = [string](Get-RequiredRecordValue $Record $Property $Description)
    if ($value -notmatch "^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$") {
        throw "$Description $Property is invalid"
    }
    $value
}

function Assert-RecordSha256 {
    param([object]$Record, [string]$Property, [string]$Description)
    $value = [string](Get-RequiredRecordValue $Record $Property $Description)
    if ($value -notmatch "^[0-9a-f]{64}$") {
        throw "$Description $Property must be a lowercase SHA-256"
    }
    $value
}

function Assert-RecordRunId {
    param([object]$Record, [string]$Description)
    $value = [string](Get-RequiredRecordValue $Record "run_id" $Description)
    if ($value -notmatch "^[1-9][0-9]{4,}$") {
        throw "$Description run_id is invalid"
    }
    $value
}

function Assert-AssetName {
    param([object]$Record, [string]$Description)
    $value = [string](Get-RequiredRecordValue $Record "filename" $Description)
    if ($value -notmatch "^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$" -or
        [IO.Path]::GetFileName($value) -cne $value) {
        throw "$Description filename is not a safe candidate asset name"
    }
    $value
}

function Assert-PlanTarget {
    param([object]$Plan)
    if ([string]$Plan.target.os -cne "windows" -or [string]$Plan.target.arch -cne "x86_64" -or
        [string]$Plan.target.gpu.vendor -cne "nvidia") {
        throw "release plan target is not the supported Windows x86_64 NVIDIA beta target"
    }
    $minimum = [string]$Plan.target.min_windows_build
    if ($minimum -notmatch "^[0-9]{5,}$" -or [int64]$minimum -lt 22000) {
        throw "release plan Windows minimum build must be at least 22000"
    }
    if ([string]$Plan.runtime_manifest.target.min_windows_build -cne $minimum) {
        throw "release plan runtime target minimum Windows build is inconsistent"
    }
    [int64]$minimum
}

function Invoke-PublisherVerifier {
    param(
        [string]$ScriptPath,
        [string[]]$Arguments,
        [string]$Description
    )
    $output = @(& $script:PublisherPython $ScriptPath @Arguments 2>&1 | ForEach-Object { [string]$_ })
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        $detail = Protect-Text (($output -join " ").Trim())
        if ([string]::IsNullOrWhiteSpace($detail)) { throw "$Description failed" }
        throw "$Description failed: $detail"
    }
}

function Get-ManifestArtifact {
    param([object]$Manifest, [string]$Id, [string]$Component)
    $componentRecord = $Manifest.payload.components.$Component
    if ($null -eq $componentRecord) {
        throw "signed runtime manifest is missing payload.components.$Component"
    }
    $ids = @($componentRecord.artifact_ids)
    if ($ids.Count -ne 1 -or [string]$ids[0] -cne $Id) {
        throw "signed runtime manifest must bind exactly $Id to $Component"
    }
    $artifacts = @($Manifest.payload.artifacts | Where-Object { [string]$_.id -ceq $Id })
    if ($artifacts.Count -ne 1) {
        throw "signed runtime manifest must contain exactly one $Id artifact"
    }
    $artifact = $artifacts[0]
    if ([string]$artifact.component -cne $Component) {
        throw "runtime artifact $Id is bound to the wrong component"
    }
    $artifact
}

function Assert-ManifestArtifactInput {
    param(
        [object]$Artifact,
        [System.IO.FileInfo]$File,
        [string]$ExpectedSha256,
        [string]$Description
    )
    $manifestSha256 = [string]$Artifact.sha256
    if ($manifestSha256 -notmatch "^[0-9a-f]{64}$") {
        throw "$Description has no lowercase SHA-256 in the signed runtime manifest"
    }
    if ($ExpectedSha256.ToLowerInvariant() -cne $manifestSha256) {
        throw "$Description input SHA-256 does not match the signed runtime manifest"
    }
    $expectedSize = 0L
    try { $expectedSize = [int64]$Artifact.size_bytes } catch { throw "$Description has no exact size in the signed runtime manifest" }
    if ($expectedSize -le 0 -or $File.Length -ne $expectedSize) {
        throw "$Description size does not match the signed runtime manifest"
    }
    Assert-Sha256 $File $manifestSha256 $Description
}

function Assert-ZipMembersSafe {
    param([System.IO.FileInfo]$Archive, [string]$Description)
    try {
        Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
        $zip = [IO.Compression.ZipFile]::OpenRead($Archive.FullName)
        try {
            $backslash = [string][char]92
            foreach ($entry in $zip.Entries) {
                $name = [string]$entry.FullName
                if ([string]::IsNullOrWhiteSpace($name) -or
                    $name.StartsWith("/") -or $name.StartsWith($backslash) -or
                    $name.IndexOf([char]0) -ge 0 -or $name.Contains(":") -or
                    $name.Split("/") -contains "." -or $name.Split("/") -contains ".." -or
                    $name.Contains($backslash)) {
                    throw "$Description contains an unsafe ZIP member"
                }
            }
        } finally {
            $zip.Dispose()
        }
    } catch [IO.InvalidDataException] {
        throw "$Description is not a readable ZIP archive"
    }
}

function Expand-VerifiedArchive {
    param([System.IO.FileInfo]$Archive, [string]$Destination, [string]$Description)
    if (Test-Path -LiteralPath $Destination) {
        throw "$Description extraction directory already exists"
    }
    Assert-ZipMembersSafe $Archive $Description
    [IO.Directory]::CreateDirectory($Destination) | Out-Null
    try {
        Expand-Archive -LiteralPath $Archive.FullName -DestinationPath $Destination -Force
    } catch {
        throw "$Description extraction failed"
    }
    $root = Assert-Directory $Destination "$Description extraction root"
    $members = @(Get-ChildItem -LiteralPath $root.FullName -Recurse -Force -ErrorAction Stop)
    if ($members.Count -eq 0) { throw "$Description archive extracted no files" }
    foreach ($member in $members) {
        if (($member.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "$Description extraction contains a reparse-point"
        }
    }
    $root
}

function Find-UniqueFile {
    param([System.IO.DirectoryInfo]$Root, [string]$Name, [string]$Description)
    $matches = @(Get-ChildItem -LiteralPath $Root.FullName -Recurse -File -Force -Filter $Name -ErrorAction Stop)
    if ($matches.Count -ne 1) {
        throw "$Description must contain exactly one $Name"
    }
    Assert-File $matches[0].FullName $Description
}

function Get-FreePort {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        [int]$listener.LocalEndpoint.Port
    } finally {
        $listener.Stop()
    }
}

function Start-IsolatedProcess {
    param(
        [System.IO.FileInfo]$Executable,
        [string[]]$Arguments,
        [System.IO.DirectoryInfo]$WorkingDirectory,
        [hashtable]$Environment,
        [string]$StdoutPath,
        [string]$StderrPath,
        [string]$Description
    )
    $null = Assert-Directory $WorkingDirectory.FullName "$Description working directory"
    $startInfo = [Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $Executable.FullName
    $startInfo.WorkingDirectory = $WorkingDirectory.FullName
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.Environment.Clear()
    foreach ($entry in $Environment.GetEnumerator()) {
        if ([string]::IsNullOrWhiteSpace([string]$entry.Key) -or $null -eq $entry.Value) {
            throw "$Description has an invalid child environment"
        }
        $startInfo.Environment[[string]$entry.Key] = [string]$entry.Value
    }
    foreach ($argument in $Arguments) {
        $startInfo.ArgumentList.Add([string]$argument)
    }
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $startInfo
    if (-not $process.Start()) {
        throw "could not start $Description"
    }
    $stdoutTask = $process.StandardOutput.ReadToEndAsync()
    $stderrTask = $process.StandardError.ReadToEndAsync()
    [pscustomobject]@{
        Process = $process
        StdoutTask = $stdoutTask
        StderrTask = $stderrTask
        StdoutPath = $StdoutPath
        StderrPath = $StderrPath
        Description = $Description
    }
}

function Save-ProcessLogs {
    param([object]$Handle)
    if ($null -eq $Handle) { return }
    try {
        $stdout = $Handle.StdoutTask.GetAwaiter().GetResult()
        [IO.File]::WriteAllText($Handle.StdoutPath, [string](Protect-Text $stdout), [Text.Encoding]::UTF8)
    } catch {
        Write-Safe ("could not save {0} stdout: {1}" -f $Handle.Description, $_.Exception.Message)
    }
    try {
        $stderr = $Handle.StderrTask.GetAwaiter().GetResult()
        [IO.File]::WriteAllText($Handle.StderrPath, [string](Protect-Text $stderr), [Text.Encoding]::UTF8)
    } catch {
        Write-Safe ("could not save {0} stderr: {1}" -f $Handle.Description, $_.Exception.Message)
    }
}

function Stop-IsolatedProcess {
    param([object]$Handle)
    if ($null -eq $Handle) { return }
    try {
        if (-not $Handle.Process.HasExited) {
            $Handle.Process.Kill($true)
        }
        $null = $Handle.Process.WaitForExit(10000)
    } catch {
        Write-Safe ("{0} cleanup warning: {1}" -f $Handle.Description, $_.Exception.Message)
    } finally {
        Save-ProcessLogs $Handle
        $Handle.Process.Dispose()
    }
}

function Assert-LoopbackUri {
    param([string]$Uri, [string]$Description)
    try { $parsed = [Uri]$Uri } catch { throw "$Description is not a valid URI" }
    if ($parsed.Scheme -ne "http" -or $parsed.Host -notin @("127.0.0.1", "localhost") -or
        $parsed.UserInfo -or $parsed.Query -or $parsed.Fragment) {
        throw "$Description must be an authenticated loopback HTTP URI"
    }
    $parsed
}

function Invoke-LocalJson {
    param(
        [string]$Uri,
        [ValidateSet("GET", "POST")][string]$Method = "GET",
        [AllowNull()][object]$Body = $null,
        [hashtable]$Headers = @{},
        [int]$RequestTimeoutSeconds = 30
    )
    $null = Assert-LoopbackUri $Uri "local request URI"
    $parameters = @{
        Uri = $Uri
        Method = $Method
        Headers = $Headers
        TimeoutSec = $RequestTimeoutSeconds
        ErrorAction = "Stop"
    }
    if ($null -ne $Body) {
        $parameters.ContentType = "application/json"
        $parameters.Body = $Body | ConvertTo-Json -Depth 30 -Compress
    }
    try {
        Invoke-RestMethod @parameters
    } catch {
        throw (Protect-Text ("request to {0} failed: {1}" -f $Uri, $_.Exception.Message))
    }
}

function Wait-LocalEndpoint {
    param(
        [string]$Uri,
        [object]$Handle,
        [int]$Timeout,
        [string]$Description,
        [scriptblock]$Ready = { param($value) $true }
    )
    $deadline = (Get-Date).AddSeconds($Timeout)
    while ((Get-Date) -lt $deadline) {
        if ($null -ne $Handle -and $Handle.Process.HasExited) {
            throw "$Description exited before becoming ready"
        }
        try {
            $value = Invoke-LocalJson $Uri -RequestTimeoutSeconds 5
            if (& $Ready $value) { return $value }
        } catch {
            if ((Get-Date) -ge $deadline) { throw "$Description did not become ready before timeout" }
        }
        Start-Sleep -Milliseconds 500
    }
    throw "$Description did not become ready before timeout"
}

function Invoke-ApiJson {
    param(
        [string]$BaseUri,
        [string]$Path,
        [ValidateSet("GET", "POST")][string]$Method = "GET",
        [AllowNull()][object]$Body = $null,
        [int]$RequestTimeoutSeconds = 60
    )
    $headers = @{ "X-Internal-Secret" = $script:ApiSecret }
    Invoke-LocalJson ($BaseUri.TrimEnd("/") + $Path) -Method $Method -Body $Body -Headers $headers -RequestTimeoutSeconds $RequestTimeoutSeconds
}

function Get-CatalogEntry {
    param([object]$Catalog, [string]$Key)
    $entries = @($Catalog.payload.entries | Where-Object { [string]$_.key -ceq $Key })
    if ($entries.Count -ne 1) {
        throw "signed model catalog must contain exactly one starter entry: $Key"
    }
    $entries[0]
}

function Get-TagRecord {
    param([object]$Tags, [string]$Model)
    $records = @($Tags.models | Where-Object {
        ([string]$_.model -ceq $Model) -or ([string]$_.name -ceq $Model)
    })
    if ($records.Count -ne 1) { return $null }
    $records[0]
}

function Get-JobStatus {
    param([string]$BaseUri, [string]$JobId)
    Invoke-ApiJson $BaseUri ("/desktop/model-catalog/download/status/{0}" -f [Uri]::EscapeDataString($JobId)) -RequestTimeoutSeconds 30
}

function Wait-JobState {
    param(
        [string]$BaseUri,
        [string]$JobId,
        [string[]]$Expected,
        [int]$Timeout,
        [string]$Description
    )
    $deadline = (Get-Date).AddSeconds($Timeout)
    $last = $null
    while ((Get-Date) -lt $deadline) {
        $last = Get-JobStatus $BaseUri $JobId
        if ([string]$last.status -in $Expected) { return $last }
        if ([string]$last.status -in @("error", "cancelled")) {
            throw "$Description entered terminal status $($last.status): $(Protect-Text ([string]$last.error))"
        }
        Start-Sleep -Seconds 1
    }
    throw "$Description did not reach $($Expected -join ', ') before timeout (last status: $($last.status))"
}

function Write-Evidence {
    if (-not $script:EvidencePathValidated -or [string]::IsNullOrWhiteSpace($EvidencePath)) { return }
    try {
        $parent = Split-Path -Parent $EvidencePath
        if (-not [string]::IsNullOrWhiteSpace($parent)) {
            [IO.Directory]::CreateDirectory($parent) | Out-Null
        }
        $json = $script:Evidence | ConvertTo-Json -Depth 20
        [IO.File]::WriteAllText($EvidencePath, (Protect-Text $json), [Text.Encoding]::UTF8)
    } catch {
        Write-Safe ("could not write smoke evidence: " + $_.Exception.Message)
    }
}

$ollamaHandle = $null
$apiHandle = $null
$runtimeManifest = $null
$catalog = $null
$ollamaPort = 0
$apiPort = 0
$apiBaseUri = $null

try {
    if ($StarterModelKey -cne "qwen3.5:9b") {
        throw "the Windows first-chat smoke is pinned to the designated qwen3.5:9b starter model"
    }
    if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) {
        throw "Windows first-chat smoke must run on Windows"
    }
    $windowsBuild = [int64][Environment]::OSVersion.Version.Build
    if ($windowsBuild -lt 22000) {
        throw "Windows first-chat smoke requires Windows build 22000 or newer"
    }

    if ([string]::IsNullOrWhiteSpace($WorkingRoot)) {
        $WorkingRoot = Join-Path ([IO.Path]::GetTempPath()) ("jinx-first-chat-" + [Guid]::NewGuid().ToString("N"))
    }
    $workingPath = [IO.Path]::GetFullPath($WorkingRoot)
    if ([IO.Path]::GetPathRoot($workingPath) -eq $workingPath) {
        throw "working root must not be a filesystem root"
    }
    if (Test-Path -LiteralPath $workingPath) {
        $existing = Assert-Directory $workingPath "working root"
        if (@(Get-ChildItem -LiteralPath $existing.FullName -Force).Count -ne 0) {
            throw "working root must be new or empty so the smoke remains isolated"
        }
    } else {
        [IO.Directory]::CreateDirectory($workingPath) | Out-Null
        $existing = Assert-Directory $workingPath "working root"
    }
    $script:SmokeRoot = $existing.FullName
    $dataRoot = Join-Path $script:SmokeRoot "durable-data"
    $libraryRoot = Join-Path $script:SmokeRoot "library"
    $modelRoot = Join-Path $script:SmokeRoot "models"
    $comfyModelsRoot = Join-Path $modelRoot "comfyui"
    $logRoot = Join-Path $script:SmokeRoot "logs"
    $temporaryRoot = Join-Path $script:SmokeRoot "temp"
    foreach ($directory in @($dataRoot, $libraryRoot, $modelRoot, $comfyModelsRoot, $logRoot, $temporaryRoot)) {
        [IO.Directory]::CreateDirectory($directory) | Out-Null
        $null = Assert-Directory $directory "smoke-owned directory"
    }
    if ([string]::IsNullOrWhiteSpace($EvidencePath)) {
        $EvidencePath = Join-Path $script:SmokeRoot "first-chat-evidence.json"
    }
    $EvidencePath = Assert-EvidencePath $EvidencePath $existing
    $script:EvidencePathValidated = $true
    $script:Evidence.durable_data_root = $dataRoot
    $script:Evidence.durable_model_root = $modelRoot

    $candidateRoot = Assert-Directory ([IO.Path]::GetFullPath($ReleaseCandidateRoot)) "release candidate root"
    $candidateAssets = Assert-Directory (Join-Path $candidateRoot.FullName "assets") "release candidate assets"
    $candidateEvidence = Assert-Directory (Join-Path $candidateRoot.FullName "evidence") "release candidate evidence"
    $candidateMetadata = Assert-Directory (Join-Path $candidateRoot.FullName "metadata") "release candidate metadata"
    $signedInputsFile = Assert-File (Join-Path $candidateEvidence.FullName "signed-inputs.json") "release signed-inputs record"
    $sourceRunsFile = Assert-File (Join-Path $candidateEvidence.FullName "source-runs.json") "release source-runs record"
    $releasePlanFile = Assert-File (Join-Path $candidateMetadata.FullName "release-plan.json") "release plan"
    $signedInputs = Read-JsonFile $signedInputsFile "release signed-inputs record"
    $sourceRuns = Read-JsonFile $sourceRunsFile "release source-runs record"
    $releasePlan = Read-JsonFile $releasePlanFile "release plan"
    if ([string]$signedInputs.schema -cne "jinx.desktop-private-beta-signed-inputs" -or
        [string]$sourceRuns.schema -cne "jinx.desktop-private-beta-source-runs" -or
        [string]$releasePlan.schema -cne "jinx.desktop-private-beta-release-plan" -or
        [int]$releasePlan.schema_version -ne 1 -or [string]$releasePlan.channel -cne "beta") {
        throw "release candidate records are not the production beta schemas"
    }
    $planMinimumBuild = Assert-PlanTarget $releasePlan
    if ($windowsBuild -lt $planMinimumBuild) {
        throw "Windows build $windowsBuild is below the release plan minimum $planMinimumBuild"
    }
    if ([string]$releasePlan.catalog.starter_model_key -cne $StarterModelKey) {
        throw "release plan starter model does not match the designated qwen3.5:9b smoke model"
    }
    $planRuntimeTemplate = [string]$releasePlan.runtime_manifest.manifest_id
    if ($planRuntimeTemplate -cne "jinx-desktop-{app_version}-windows-x86_64" -or
        [string]$releasePlan.catalog.catalog_id -notmatch "^[A-Za-z0-9][A-Za-z0-9._-]{2,63}$") {
        throw "release plan runtime or catalog identity template is unsupported"
    }

    $runtimeRecord = $signedInputs.runtime
    $catalogRecord = $signedInputs.catalog
    $runtimeManifestName = Assert-AssetName $runtimeRecord "signedInputs.runtime"
    $catalogName = Assert-AssetName $catalogRecord "signedInputs.catalog"
    $runtimeEnvelopeSha256 = Assert-RecordSha256 $runtimeRecord "sha256" "signedInputs.runtime"
    $catalogEnvelopeSha256 = Assert-RecordSha256 $catalogRecord "sha256" "signedInputs.catalog"
    $runtimeManifestId = Assert-RecordIdentifier $runtimeRecord "manifest_id" "signedInputs.runtime"
    $catalogId = Assert-RecordIdentifier $catalogRecord "catalog_id" "signedInputs.catalog"
    $runtimeVersion = Assert-RecordIdentifier $runtimeRecord "version" "signedInputs.runtime"
    $catalogVersion = Assert-RecordIdentifier $catalogRecord "version" "signedInputs.catalog"
    $runtimeManifestKeyId = Assert-RecordIdentifier $runtimeRecord "key_id" "signedInputs.runtime"
    $catalogKeyId = Assert-RecordIdentifier $catalogRecord "key_id" "signedInputs.catalog"
    if ($catalogId -cne [string]$releasePlan.catalog.catalog_id) {
        throw "signedInputs.catalog.catalog_id does not match the release plan"
    }

    $backendSource = $sourceRuns.backend
    $ollamaSource = $sourceRuns.ollama
    $backendRunId = Assert-RecordRunId $backendSource "sourceRuns.backend"
    $ollamaRunId = Assert-RecordRunId $ollamaSource "sourceRuns.ollama"
    if ($backendRunId -cne [string]$releasePlan.verified_milestones.backend.run_id -or
        $ollamaRunId -cne [string]$releasePlan.verified_milestones.ollama.run_id) {
        throw "source-runs workflow IDs do not match the release plan verified milestones"
    }
    if ([string](Get-RequiredRecordValue $backendSource "artifact" "sourceRuns.backend") -cne
        [string]$releasePlan.verified_milestones.backend.artifact -or
        [string](Get-RequiredRecordValue $ollamaSource "artifact" "sourceRuns.ollama") -cne
        [string]$releasePlan.verified_milestones.ollama.artifact) {
        throw "source-runs artifact identities do not match the release plan verified milestones"
    }
    $backendAssetName = Assert-AssetName $backendSource "sourceRuns.backend"
    $ollamaAssetName = Assert-AssetName $ollamaSource "sourceRuns.ollama"
    $backendSha256 = Assert-RecordSha256 $backendSource "sha256" "sourceRuns.backend"
    $ollamaSha256 = Assert-RecordSha256 $ollamaSource "sha256" "sourceRuns.ollama"
    $backendArchive = Assert-File (Join-Path $candidateAssets.FullName $backendAssetName) "release candidate backend bundle"
    $ollamaArchive = Assert-File (Join-Path $candidateAssets.FullName $ollamaAssetName) "release candidate Ollama archive"
    Assert-Sha256 $backendArchive $backendSha256 "release candidate backend bundle"
    Assert-Sha256 $ollamaArchive $ollamaSha256 "release candidate Ollama archive"
    $runtimeFile = Assert-File (Join-Path $candidateAssets.FullName $runtimeManifestName) "release candidate runtime manifest"
    $runtimeKey = Assert-File $RuntimeManifestPublicKeyPath "runtime-manifest public key"
    $catalogFile = Assert-File (Join-Path $candidateAssets.FullName $catalogName) "release candidate model catalog"
    $catalogKey = Assert-File $CatalogPublicKeyPath "model-catalog public key"
    Assert-Sha256 $runtimeFile $runtimeEnvelopeSha256 "release candidate runtime manifest"
    Assert-Sha256 $catalogFile $catalogEnvelopeSha256 "release candidate model catalog"
    $script:Evidence.release_candidate_root = $candidateRoot.FullName
    $script:Evidence.signed_inputs = [ordered]@{
        runtime_manifest_id = $runtimeManifestId
        catalog_id = $catalogId
        runtime_key_id = $runtimeManifestKeyId
        catalog_key_id = $catalogKeyId
        runtime_envelope_sha256 = $runtimeEnvelopeSha256
        catalog_envelope_sha256 = $catalogEnvelopeSha256
    }
    $script:Evidence.source_runs = [ordered]@{
        backend_run_id = $backendRunId
        ollama_run_id = $ollamaRunId
        backend_sha256 = $backendSha256
        ollama_sha256 = $ollamaSha256
    }
    $publisherPythonCommand = Get-Command python -CommandType Application -ErrorAction Stop |
        Select-Object -First 1
    $script:PublisherPython = $publisherPythonCommand.Path
    if ([string]::IsNullOrWhiteSpace($script:PublisherPython) -or
        -not (Test-Path -LiteralPath $script:PublisherPython -PathType Leaf)) {
        throw "publisher Python executable could not be resolved"
    }

    # Parse only to discover capability arguments and artifact bindings. The
    # publisher verifier below remains the authorization decision.
    $runtimeManifest = Read-JsonFile $runtimeFile "signed runtime manifest"
    $runtimePayload = $runtimeManifest.payload
    if ($null -eq $runtimePayload) {
        throw "signed runtime manifest has no payload"
    }
    if ([string]::IsNullOrWhiteSpace($ClientVersion)) {
        $ClientVersion = [string]$runtimePayload.release.app_version
    }
    if ([string]::IsNullOrWhiteSpace($ApiVersion)) {
        $ApiVersion = [string]$runtimePayload.compatibility.api_version
    }
    if ($ClientVersion -notmatch "^\d+\.\d+\.\d+(?:\.[0-9]+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$" -or
        $ApiVersion -notmatch "^\d+\.\d+\.\d+(?:\.[0-9]+)?(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$") {
        throw "signed runtime manifest client/API version is invalid"
    }
    $expectedRuntimeId = $planRuntimeTemplate.Replace("{app_version}", $ClientVersion)
    $expectedRuntimeName = "jinx-runtime-manifest-{0}-beta.json" -f $ClientVersion
    if ([string]$signedInputs.runtime.manifest_id -cne $runtimeManifestId -or
        [string]$runtimePayload.manifest_id -cne $runtimeManifestId -or
        $runtimeManifestId -cne $expectedRuntimeId -or
        $runtimeManifestName -cne $expectedRuntimeName -or
        [string]$runtimePayload.release.runtime_version -cne $runtimeVersion -or
        [string]$runtimePayload.target.os -cne "windows" -or
        [string]$runtimePayload.target.arch -cne "x86_64" -or
        [string]$runtimePayload.target.min_windows_build -cne [string]$planMinimumBuild -or
        [string]$runtimePayload.target.gpu.vendor -cne "nvidia") {
        throw "signedInputs.runtime identity does not match the release plan and signed runtime payload"
    }
    $requiredCapabilities = @($runtimeManifest.payload.compatibility.required_capabilities)
    if ($requiredCapabilities.Count -ne 1 -or $requiredCapabilities[0] -cne "chat") {
        throw "signed runtime manifest must require exactly the chat capability"
    }
    $runtimeVerifyArgs = @(
        "verify", $runtimeFile.FullName,
        "--public-key", $runtimeKey.FullName,
        "--key-id", $runtimeManifestKeyId,
        "--target-os", "windows",
        "--target-arch", "x86_64",
        "--windows-build", [string]$windowsBuild,
        "--client-version", $ClientVersion,
        "--api-version", $ApiVersion
    )
    foreach ($capability in $requiredCapabilities) {
        $runtimeVerifyArgs += @("--capability", [string]$capability)
    }
    Invoke-PublisherVerifier (Join-Path $PSScriptRoot "runtime_manifest.py") $runtimeVerifyArgs "signed runtime manifest verification"
    if ([string]$runtimePayload.release.channel -cne "beta" -or @($runtimePayload.bundled_models).Count -ne 0) {
        throw "signed runtime manifest is not a beta manifest with no bundled model weights"
    }
    if ([string]$runtimePayload.compatibility.api_version -cne $ApiVersion) {
        throw "signed runtime manifest API version does not match the smoke input"
    }
    if ([string]$runtimePayload.release.app_version -cne $ClientVersion) {
        throw "signed runtime manifest app version does not match the smoke input"
    }
    $backendArtifact = Get-ManifestArtifact $runtimeManifest "backend-bundle" "backend"
    $ollamaArtifact = Get-ManifestArtifact $runtimeManifest "ollama-standalone" "ollama"
    $expectedOllamaVersion = [string]$releasePlan.verified_milestones.ollama.runtime_version
    if ([string]$runtimePayload.components.ollama.version -cne $expectedOllamaVersion -or
        [string]$ollamaArtifact.version -cne $expectedOllamaVersion) {
        throw "signed runtime Ollama version does not match the verified milestone"
    }
    if ([string]$backendArtifact.download_name -cne $backendAssetName -or
        [string]$ollamaArtifact.download_name -cne $ollamaAssetName) {
        throw "signed runtime artifacts do not match the release candidate source-runs asset names"
    }
    Assert-ManifestArtifactInput $backendArtifact $backendArchive $backendSha256 "backend bundle"
    Assert-ManifestArtifactInput $ollamaArtifact $ollamaArchive $ollamaSha256 "Ollama archive"
    $script:Evidence.runtime_manifest = [ordered]@{
        manifest_id = [string]$runtimePayload.manifest_id
        runtime_version = $runtimeVersion
        key_id = $runtimeManifestKeyId
        envelope_sha256 = $runtimeEnvelopeSha256
    }

    # No --development flag is permitted here. A checked-in fixture therefore
    # fails before any managed process or model download is started.
    Invoke-PublisherVerifier (Join-Path $PSScriptRoot "model_catalog.py") @(
        "verify", $catalogFile.FullName,
        "--public-key", $catalogKey.FullName,
        "--key-id", $catalogKeyId,
        "--client-version", $ClientVersion
    ) "signed model catalog verification"
    $catalog = Read-JsonFile $catalogFile "signed model catalog"
    if ([string]$signedInputs.catalog.catalog_id -cne $catalogId -or
        [string]$catalog.payload.catalog_id -cne $catalogId -or
        [string]$catalog.payload.catalog_version -cne $catalogVersion -or
        $catalogName -cne ("jinx-model-catalog-{0}-beta.json" -f $catalogVersion)) {
        throw "signedInputs.catalog identity does not match the signed catalog payload"
    }
    $entry = Get-CatalogEntry $catalog $StarterModelKey
    if ([string]$entry.kind -cne "chat" -or [string]$entry.status -cne "downloadable") {
        throw "signed catalog starter entry is not downloadable chat metadata"
    }
    if ([string]$entry.provenance.status -cne "audited" -or @($entry.blocked_reasons).Count -ne 0) {
        throw "signed catalog starter entry is not audited"
    }
    if ([string]$entry.acquisition.mode -cne "direct" -or [bool]$entry.acquisition.requires_user_acceptance) {
        throw "signed catalog starter entry has an unsupported acquisition gate"
    }
    $identity = $entry.provider_identity
    if ($null -eq $identity -or [string]$identity.provider -cne "ollama" -or
        [string]$identity.model -cne $StarterModelKey -or
        [string]$entry.source.revision -cne [string]$identity.manifest_sha256 -or
        [string]$identity.manifest_sha256 -notmatch "^[0-9a-f]{64}$" -or
        [int64]$identity.size_bytes -le 0) {
        throw "signed catalog starter entry has no exact Ollama provider identity"
    }
    $layers = @($identity.layers)
    if ($layers.Count -eq 0) { throw "signed catalog starter entry has no Ollama provider layers" }
    $layerIds = @()
    foreach ($layer in $layers) {
        if ([string]$layer.id -notmatch "^[A-Za-z0-9][A-Za-z0-9._-]*$" -or
            [string]$layer.sha256 -notmatch "^[0-9a-f]{64}$" -or [int64]$layer.size_bytes -le 0) {
            throw "signed catalog starter entry has an invalid Ollama provider layer identity"
        }
        $layerIds += [string]$layer.id
    }
    if (@($layerIds | Sort-Object -Unique).Count -ne $layers.Count) {
        throw "signed catalog starter entry has duplicate Ollama provider layers"
    }
    if ([int64]$entry.storage.download_size_bytes -ne [int64]$identity.size_bytes) {
        throw "signed catalog starter entry storage size does not match provider identity"
    }
    $script:Evidence.catalog = [ordered]@{
        catalog_id = [string]$catalog.payload.catalog_id
        catalog_version = [string]$catalog.payload.catalog_version
        key_id = $catalogKeyId
        envelope_sha256 = $catalogEnvelopeSha256
        provider_manifest_sha256 = [string]$identity.manifest_sha256
        provider_size_bytes = [int64]$identity.size_bytes
    }

    $backendExtract = Join-Path $script:SmokeRoot "backend-runtime"
    $ollamaExtract = Join-Path $script:SmokeRoot "ollama-runtime"
    $backendRoot = Expand-VerifiedArchive $backendArchive $backendExtract "backend bundle"
    $ollamaRoot = Expand-VerifiedArchive $ollamaArchive $ollamaExtract "Ollama archive"
    $backendPython = Assert-File (Join-Path $backendRoot.FullName "python\python.exe") "managed backend Python"
    $backendWorkingDirectory = Assert-Directory (Join-Path $backendRoot.FullName "backend") "managed backend working directory"
    $backendEntrypoint = Assert-File (Join-Path $backendWorkingDirectory.FullName "api\main.py") "managed backend API"
    $ollamaExecutable = Find-UniqueFile $ollamaRoot "ollama.exe" "Ollama runtime"

    $ollamaPort = Get-FreePort
    $ollamaBaseUri = "http://127.0.0.1:$ollamaPort"
    $ollamaEnvironment = @{
        OLLAMA_HOST = "127.0.0.1:$ollamaPort"
        OLLAMA_MODELS = $modelRoot
        HOME = $script:SmokeRoot
        USERPROFILE = $script:SmokeRoot
        TEMP = $temporaryRoot
        TMP = $temporaryRoot
        PATH = (($ollamaRoot.FullName), ($env:SystemRoot + "\System32")) -join ";"
        SystemRoot = $env:SystemRoot
        windir = $env:windir
    }
    $ollamaHandle = Start-IsolatedProcess $ollamaExecutable @("serve") $ollamaRoot $ollamaEnvironment `
        (Join-Path $logRoot "ollama-1.stdout.log") (Join-Path $logRoot "ollama-1.stderr.log") "managed Ollama"
    $null = Wait-LocalEndpoint ($ollamaBaseUri + "/api/tags") $ollamaHandle $StartupTimeoutSeconds "managed Ollama"
    $tagsBefore = Invoke-LocalJson ($ollamaBaseUri + "/api/tags")
    if ($null -ne (Get-TagRecord $tagsBefore $StarterModelKey)) {
        throw "isolated Ollama model storage already contains the starter model"
    }

    $apiPort = Get-FreePort
    $apiBaseUri = "http://127.0.0.1:$apiPort"
    Assert-LoopbackUri $apiBaseUri "managed API endpoint" | Out-Null
    $script:ApiSecret = [Guid]::NewGuid().ToString("N")
    $script:SmokeSecrets += $script:ApiSecret
    $apiEnvironment = @{
        API_SHARED_SECRET = $script:ApiSecret
        JINX_DESKTOP_RUNTIME = "1"
        WEB_ORIGIN = $apiBaseUri
        JINX_RUNTIME_MANIFEST_VERSION = [string]$runtimePayload.release.runtime_version
        JINX_API_VERSION = $ApiVersion
        JINX_DATA_DIR = $dataRoot
        JINX_LIBRARY_PATH = $libraryRoot
        LOCAL_LLM_URL = $ollamaBaseUri
        COMFYUI_URL = "http://127.0.0.1:1"
        COMFYUI_MODELS_DIR = $comfyModelsRoot
        JINX_MODEL_CATALOG_PATH = $catalogFile.FullName
        JINX_MODEL_CATALOG_PUBLIC_KEY = $catalogKey.FullName
        JINX_MODEL_CATALOG_KEY_ID = $catalogKeyId
        JINX_MODEL_CATALOG_ALLOW_DEVELOPMENT = "0"
        PYTHONUNBUFFERED = "1"
        PYTHONNOUSERSITE = "1"
        HOME = $script:SmokeRoot
        USERPROFILE = $script:SmokeRoot
        TEMP = $temporaryRoot
        TMP = $temporaryRoot
        SystemRoot = $env:SystemRoot
        windir = $env:windir
        PATH = @(
            $backendRoot.FullName,
            $backendPython.Directory.FullName,
            (Join-Path $backendRoot.FullName "python"),
            (Join-Path $backendRoot.FullName "python\DLLs"),
            $backendWorkingDirectory.FullName,
            ($env:SystemRoot + "\System32")
        ) -join ";"
    }
    $apiArguments = @(
        "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", [string]$apiPort
    )
    $apiHandle = Start-IsolatedProcess $backendPython $apiArguments $backendWorkingDirectory $apiEnvironment `
        (Join-Path $logRoot "api-1.stdout.log") (Join-Path $logRoot "api-1.stderr.log") "managed FastAPI"
    $health = Wait-LocalEndpoint ($apiBaseUri + "/health") $apiHandle $StartupTimeoutSeconds "managed FastAPI" {
        param($value) $value.ok -eq $true
    }
    if ($health.ok -ne $true) { throw "managed FastAPI health response was not healthy" }
    $handshake = Invoke-ApiJson $apiBaseUri "/desktop/handshake/v1" -RequestTimeoutSeconds 30
    if ($handshake.contract_version -ne 1 -or [string]$handshake.api_version -cne $ApiVersion -or
        [string]$handshake.runtime_manifest_version -cne [string]$runtimePayload.release.runtime_version -or
        [string]$handshake.components.ollama.status -cne "healthy" -or
        [string]$handshake.capabilities.chat.status -cne "supported") {
        throw "managed FastAPI handshake did not prove the local chat capability"
    }
    $catalogSnapshot = Invoke-ApiJson $apiBaseUri "/desktop/model-catalog" -RequestTimeoutSeconds 30
    if ([string]$catalogSnapshot.status -cne "verified") {
        throw "managed FastAPI did not expose a verified signed model catalog"
    }
    $apiEntry = Get-CatalogEntry ([pscustomobject]@{ payload = [pscustomobject]@{ entries = $catalogSnapshot.entries } }) $StarterModelKey
    if ([string]$apiEntry.status -cne "downloadable" -or [string]$apiEntry.provider_identity.manifest_sha256 -cne [string]$identity.manifest_sha256) {
        throw "managed FastAPI catalog snapshot does not match the verified starter identity"
    }

    $download = Invoke-ApiJson $apiBaseUri "/desktop/model-catalog/download" "POST" @{ key = $StarterModelKey } $TimeoutSeconds
    $jobId = [string]$download.job_id
    if ([string]::IsNullOrWhiteSpace($jobId)) { throw "catalog download did not return a durable job id" }
    $script:Evidence.job_id = $jobId
    $runningDeadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $running = $null
    while ((Get-Date) -lt $runningDeadline) {
        $running = Get-JobStatus $apiBaseUri $jobId
        if ([string]$running.status -eq "done") {
            throw "starter model download completed before restart/resume evidence could be collected"
        }
        if ([string]$running.status -in @("error", "cancelled", "interrupted")) {
            throw "starter model download entered unexpected status $($running.status): $(Protect-Text ([string]$running.error))"
        }
        if ([string]$running.status -eq "running" -and [int64]$running.bytes_done -gt 0) { break }
        Start-Sleep -Seconds 1
    }
    if ($null -eq $running -or [string]$running.status -ne "running" -or [int64]$running.bytes_done -le 0) {
        throw "starter model download did not produce a verified partial durable state before timeout"
    }
    $script:Evidence.initial_bytes_done = [int64]$running.bytes_done

    $pause = Invoke-ApiJson $apiBaseUri ("/jobs/{0}/pause?user_id=local" -f [Uri]::EscapeDataString($jobId)) "POST" $null 30
    if (-not [bool]$pause.ok) { throw "durable starter model job could not be paused" }
    $paused = Wait-JobState $apiBaseUri $jobId @("paused") ([Math]::Min($TimeoutSeconds, 120)) "starter model pause"
    if ([int64]$paused.bytes_done -le 0) { throw "paused starter model job has no durable partial progress" }
    $script:Evidence.paused_bytes_done = [int64]$paused.bytes_done

    # Stop both managed children while the durable job remains paused. Their
    # process-owned environments disappear with the process; the data/model
    # roots and the SQLite job row remain untouched for the second launch.
    Stop-IsolatedProcess $apiHandle
    $apiHandle = $null
    Stop-IsolatedProcess $ollamaHandle
    $ollamaHandle = $null
    $script:Evidence.restarted = $true

    $ollamaHandle = Start-IsolatedProcess $ollamaExecutable @("serve") $ollamaRoot $ollamaEnvironment `
        (Join-Path $logRoot "ollama-2.stdout.log") (Join-Path $logRoot "ollama-2.stderr.log") "managed Ollama after restart"
    $null = Wait-LocalEndpoint ($ollamaBaseUri + "/api/tags") $ollamaHandle $StartupTimeoutSeconds "managed Ollama after restart"
    $apiHandle = Start-IsolatedProcess $backendPython $apiArguments $backendWorkingDirectory $apiEnvironment `
        (Join-Path $logRoot "api-2.stdout.log") (Join-Path $logRoot "api-2.stderr.log") "managed FastAPI after restart"
    $null = Wait-LocalEndpoint ($apiBaseUri + "/health") $apiHandle $StartupTimeoutSeconds "managed FastAPI after restart" {
        param($value) $value.ok -eq $true
    }
    $afterRestart = Get-JobStatus $apiBaseUri $jobId
    if ([string]$afterRestart.status -notin @("paused", "interrupted")) {
        throw "durable job did not survive the managed-process restart (status: $($afterRestart.status))"
    }
    $resume = Invoke-ApiJson $apiBaseUri ("/jobs/{0}/resume?user_id=local" -f [Uri]::EscapeDataString($jobId)) "POST" $null 30
    if (-not [bool]$resume.ok -or [string]$resume.status -cne "queued") {
        throw "durable starter model job could not be resumed after restart"
    }
    $script:Evidence.resumed = $true
    $done = Wait-JobState $apiBaseUri $jobId @("done") $TimeoutSeconds "starter model resume"
    $script:Evidence.final_job_status = [string]$done.status
    if ([int64]$done.bytes_done -ne [int64]$identity.size_bytes -or [int64]$done.bytes_total -ne [int64]$identity.size_bytes) {
        throw "completed starter model job size does not match the signed provider identity"
    }

    $tagsAfter = Invoke-LocalJson ($ollamaBaseUri + "/api/tags")
    $installed = Get-TagRecord $tagsAfter $StarterModelKey
    if ($null -eq $installed -or [string]$installed.model -ne $StarterModelKey -or
        [string]$installed.digest -cne [string]$identity.manifest_sha256 -or
        [int64]$installed.size -ne [int64]$identity.size_bytes) {
        throw "Ollama did not expose the exact signed starter provider identity after resume"
    }
    $chatStatus = Invoke-ApiJson $apiBaseUri ("/models/chat-status?tag={0}" -f [Uri]::EscapeDataString($StarterModelKey)) -RequestTimeoutSeconds 30
    if ($chatStatus.installed -ne $true) { throw "FastAPI did not recognize the resumed starter model as installed" }
    $assets = Invoke-ApiJson $apiBaseUri "/desktop/model-assets?kind=chat" -RequestTimeoutSeconds 30
    $asset = @($assets.assets | Where-Object { [string]$_.key -ceq $StarterModelKey })
    if ($asset.Count -ne 1 -or $asset[0].verified -ne $true -or
        [string]$asset[0].content_identity.digest -cne [string]$identity.manifest_sha256) {
        throw "FastAPI did not persist a verified chat model asset after resume"
    }

    $session = Invoke-ApiJson $apiBaseUri "/chat/sessions" "POST" @{
        user_id = "local"
        model = $StarterModelKey
        workflow = "general"
        internet_enabled = $false
    } 60
    $sessionId = [string]$session.session_id
    if ([string]::IsNullOrWhiteSpace($sessionId) -or [string]$session.model -cne $StarterModelKey) {
        throw "FastAPI could not create a local starter-model chat session"
    }
    $chatResponse = Invoke-ApiJson $apiBaseUri "/chat" "POST" @{
        user_id = "local"
        session_id = $sessionId
        message = "Reply with a short local readiness confirmation."
        allow_image_generation = $false
        image_mode = "chat"
    } $TimeoutSeconds
    if ([string]::IsNullOrWhiteSpace([string]$chatResponse.reply) -or
        [string]$chatResponse.backend -cne ("local:{0}" -f $StarterModelKey) -or
        [string]$chatResponse.model -cne $StarterModelKey -or
        [string]$chatResponse.mode -cne "chat") {
        throw "local first-chat response was empty or was not served by the designated Ollama model"
    }
    $script:Evidence.chat_reply_non_empty = $true
    $messages = Invoke-ApiJson $apiBaseUri ("/chat/sessions/{0}/messages?user_id=local" -f [Uri]::EscapeDataString($sessionId)) -RequestTimeoutSeconds 30
    $roles = @($messages.messages | ForEach-Object { [string]$_.role })
    if ($roles -notcontains "USER" -or $roles -notcontains "CHATBOT") {
        throw "first-chat response was not persisted in the durable session"
    }
    $script:Evidence.outcome = "pass"
    Write-Safe ("Windows first-chat smoke passed: model {0}, durable job {1}, restart/resume and local reply verified" -f $StarterModelKey, $jobId)
} catch {
    $script:Evidence.outcome = "fail"
    $script:Evidence.error = Protect-Text $_.Exception.Message
    Write-Error (Protect-Text $_.Exception.Message)
    exit 1
} finally {
    Stop-IsolatedProcess $apiHandle
    Stop-IsolatedProcess $ollamaHandle
    Write-Evidence
}
