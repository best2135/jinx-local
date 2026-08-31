[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ComfyUiRoot,
    [Parameter(Mandatory = $true)][string]$ModelsRoot,
    [Parameter(Mandatory = $true)][string]$CheckpointPath,
    [Parameter(Mandatory = $true)][string]$RuntimeManifestPath,
    [Parameter(Mandatory = $true)][string]$RuntimeManifestSha256,
    [Parameter(Mandatory = $true)][string]$RuntimeManifestPublicKeyPath,
    [Parameter(Mandatory = $true)][string]$RuntimeManifestKeyId,
    [Parameter(Mandatory = $true)][string]$CatalogPath,
    [Parameter(Mandatory = $true)][string]$CatalogSha256,
    [Parameter(Mandatory = $true)][string]$CatalogPublicKeyPath,
    [Parameter(Mandatory = $true)][string]$CatalogKeyId,
    [string]$ModelKey = "base",
    [string]$PythonCommand = "python",
    [int]$Port = 8188,
    [int]$TimeoutSeconds = 300
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Get-SecretValues {
    $names = @("API_SHARED_SECRET", "JINX_SMOKE_SECRET", "JINX_MODEL_CATALOG_PUBLIC_KEY", "JINX_RUNTIME_MANIFEST_PUBLIC_KEY")
    @(
        foreach ($name in $names) {
            $value = [Environment]::GetEnvironmentVariable($name)
            if (-not [string]::IsNullOrEmpty($value)) { $value }
        }
    ) | Sort-Object Length -Descending -Unique
}

function Protect-Text {
    param([AllowNull()][string]$Text)
    $safe = if ($null -eq $Text) { "" } else { $Text }
    foreach ($secret in (Get-SecretValues)) { $safe = $safe.Replace($secret, "[redacted]") }
    $safe
}

function Write-Safe {
    param([string]$Message)
    Write-Host (Protect-Text $Message)
}

function Assert-Directory {
    param([string]$Path, [string]$Description)
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    if (-not $item.PSIsContainer -or (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0)) {
        throw "$Description must be a real directory: $Path"
    }
    $item
}

function Assert-File {
    param([string]$Path, [string]$Description)
    $item = Get-Item -LiteralPath $Path -ErrorAction Stop
    if ($item.PSIsContainer -or (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) -or $item.Length -le 0) {
        throw "$Description must be a non-empty regular file: $Path"
    }
    $item
}

function Assert-Sha256 {
    param([string]$Path, [string]$Expected, [string]$Description)
    if ($Expected -notmatch "^[0-9a-fA-F]{64}$") { throw "$Description SHA-256 pin is invalid" }
    $actual = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Expected.ToLowerInvariant()) { throw "$Description SHA-256 does not match its signed pin" }
}

function Invoke-VerifiedEnvelope {
    param(
        [string]$Verifier,
        [string]$Envelope,
        [string]$PublicKey,
        [string]$KeyId,
        [string[]]$ExtraArguments
    )
    $output = & $PythonCommand $Verifier verify $Envelope --public-key $PublicKey --key-id $KeyId @ExtraArguments 2>&1
    if ($LASTEXITCODE -ne 0) { throw (Protect-Text ("signed envelope verification failed: " + ($output -join " "))) }
}

function Get-CatalogEntry {
    param([object]$Envelope, [string]$Key)
    $entries = @($Envelope.payload.entries | Where-Object { $_.key -eq $Key })
    if ($entries.Count -ne 1) { throw "signed model catalog must contain exactly one requested model entry: $Key" }
    $entry = $entries[0]
    if ($entry.kind -ne "image" -or $entry.status -eq "unavailable") { throw "signed model catalog entry is not an available image: $Key" }
    $entry
}

function New-SdxlGraph {
    param([string]$CheckpointName)
    # Keep this graph aligned with api/image_models.py's standard SDXL branch.
    [ordered]@{
        "3" = @{ class_type = "KSampler"; inputs = @{ cfg = 4; denoise = 1; sampler_name = "dpmpp_2m"; scheduler = "karras"; seed = 424242; steps = 30; model = @("4", 0); positive = @("6", 0); negative = @("7", 0); latent_image = @("5", 0) } }
        "4" = @{ class_type = "CheckpointLoaderSimple"; inputs = @{ ckpt_name = $CheckpointName } }
        "5" = @{ class_type = "EmptyLatentImage"; inputs = @{ width = 1024; height = 1024; batch_size = 1 } }
        "6" = @{ class_type = "CLIPTextEncode"; inputs = @{ text = "a simple landscape at sunrise"; clip = @("4", 1) } }
        "7" = @{ class_type = "CLIPTextEncode"; inputs = @{ text = "blurry, low quality"; clip = @("4", 1) } }
        "8" = @{ class_type = "VAEDecode"; inputs = @{ samples = @("3", 0); vae = @("4", 2) } }
        "9" = @{ class_type = "SaveImage"; inputs = @{ filename_prefix = "jinx_windows_smoke"; images = @("8", 0) } }
    }
}

function Start-ComfyUi {
    param(
        [IO.FileInfo]$Python,
        [IO.FileInfo]$Entrypoint,
        [IO.DirectoryInfo]$Root,
        [string]$ModelDirectory,
        [int]$ListenPort
    )
    $nativeCandidates = @(
        $Root.FullName,
        (Join-Path $Root.FullName "python"),
        (Join-Path $Root.FullName "python\DLLs"),
        (Join-Path $Root.FullName "python\Lib\site-packages\torch\lib"),
        (Join-Path $Root.FullName "python\Lib\site-packages\nvidia\cublas\bin"),
        (Join-Path $Root.FullName "python\Lib\site-packages\nvidia\cuda_runtime\bin"),
        (Join-Path $Root.FullName "python\Lib\site-packages\nvidia\cudnn\bin")
    )
    $nativeDllPath = @(
        foreach ($candidate in $nativeCandidates) {
            if (Test-Path -LiteralPath $candidate -PathType Container) {
                (Assert-Directory $candidate "native DLL directory").FullName
            }
        }
    ) -join ";"
    if ([string]::IsNullOrWhiteSpace($nativeDllPath)) { throw "no staged native DLL directories are available" }

    $startInfo = [Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $Python.FullName
    $startInfo.WorkingDirectory = $Root.FullName
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.Environment.Clear()
    $startInfo.Environment["PYTHONUNBUFFERED"] = "1"
    $startInfo.Environment["PYTHONNOUSERSITE"] = "1"
    $startInfo.Environment["COMFYUI_MODELS_DIR"] = $ModelDirectory
    $startInfo.Environment["PATH"] = $nativeDllPath
    foreach ($argument in @($Entrypoint.FullName, "--listen", "127.0.0.1", "--port", [string]$ListenPort, "--disable-auto-launch")) {
        $startInfo.ArgumentList.Add($argument)
    }
    $child = [Diagnostics.Process]::new()
    $child.StartInfo = $startInfo
    if (-not $child.Start()) { throw "could not start staged ComfyUI" }
    $child
}

$process = $null
$temporary = Join-Path ([IO.Path]::GetTempPath()) ("jinx-image-smoke-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $temporary -Force | Out-Null
try {
    if ($Port -lt 1 -or $Port -gt 65535) { throw "ComfyUI port must be between 1 and 65535" }
    if ($TimeoutSeconds -lt 30 -or $TimeoutSeconds -gt 1800) { throw "smoke timeout must be between 30 and 1800 seconds" }
    $comfyRoot = Assert-Directory $ComfyUiRoot "ComfyUI root"
    $null = Assert-Directory $ModelsRoot "ComfyUI model root"
    $checkpoint = Assert-File $CheckpointPath "checkpoint"
    $manifest = Assert-File $RuntimeManifestPath "runtime manifest"
    $catalog = Assert-File $CatalogPath "model catalog"
    $null = Assert-File $RuntimeManifestPublicKeyPath "runtime manifest public key"
    $null = Assert-File $CatalogPublicKeyPath "catalog public key"
    Assert-Sha256 $manifest $RuntimeManifestSha256 "runtime manifest"
    Assert-Sha256 $catalog $CatalogSha256 "model catalog"
    $modelsRootPath = [IO.Path]::GetFullPath($ModelsRoot)
    if (-not $modelsRootPath.EndsWith("\")) { $modelsRootPath += "\" }
    $checkpointPath = [IO.Path]::GetFullPath($checkpoint.FullName)
    if (-not $checkpointPath.StartsWith($modelsRootPath, [StringComparison]::OrdinalIgnoreCase)) {
        throw "checkpoint must be staged below the supplied ComfyUI model root"
    }
    $nvidiaSmi = Get-Command "nvidia-smi.exe" -ErrorAction SilentlyContinue
    if ($null -eq $nvidiaSmi) { throw "NVIDIA driver is unavailable; this smoke requires a real NVIDIA Windows runner" }
    $gpu = & $nvidiaSmi.Source --query-gpu=name --format=csv,noheader 2>&1
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace(($gpu -join "").Trim())) {
        throw "NVIDIA GPU health check failed"
    }
    Write-Safe ("NVIDIA GPU detected: " + ($gpu -join ", "))

    $python = Assert-File (Join-Path $comfyRoot.FullName "python\python.exe") "ComfyUI embedded Python"
    $entrypoint = Assert-File (Join-Path $comfyRoot.FullName "main.py") "ComfyUI entrypoint"
    $dlls = @(Get-ChildItem -LiteralPath (Join-Path $comfyRoot.FullName "python") -Filter "*.dll" -File)
    if ($dlls.Count -eq 0) { throw "ComfyUI embedded Python directory contains no DLLs" }
    $pth = @(Get-ChildItem -LiteralPath (Join-Path $comfyRoot.FullName "python") -Filter "*_pth" -File)
    if ($pth.Count -ne 1) { throw "ComfyUI embedded Python must contain exactly one isolated _pth file" }

    Invoke-VerifiedEnvelope "scripts/runtime_manifest.py" $manifest.FullName $RuntimeManifestPublicKeyPath $RuntimeManifestKeyId @(
        "--target-os", "windows", "--target-arch", "x86_64", "--capability", "image"
    )
    Invoke-VerifiedEnvelope "scripts/model_catalog.py" $catalog.FullName $CatalogPublicKeyPath $CatalogKeyId @("--client-version", "0.1.0")
    $catalogEnvelope = Get-Content -Raw -LiteralPath $catalog.FullName | ConvertFrom-Json
    $entry = Get-CatalogEntry $catalogEnvelope $ModelKey
    $fileRecords = @($entry.files | Where-Object { $_.filename -eq $checkpoint.Name })
    if ($fileRecords.Count -ne 1) { throw "signed model catalog does not pin checkpoint $($checkpoint.Name) for $ModelKey" }
    Assert-Sha256 $checkpoint.FullName ([string]$fileRecords[0].sha256) "checkpoint"
    if ([string]$fileRecords[0].subfolder -ne "checkpoints") { throw "signed checkpoint must use the checkpoints subfolder" }

    $process = Start-ComfyUi $python $entrypoint $comfyRoot $modelsRootPath $Port
    $baseUri = "http://127.0.0.1:$Port"
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    $stats = $null
    $objectInfo = $null
    do {
        Start-Sleep -Milliseconds 500
        if ($process.HasExited) { throw "ComfyUI exited before its health endpoints became ready" }
        try {
            $stats = Invoke-RestMethod -Uri "$baseUri/system_stats" -Method Get -TimeoutSec 5
            $objectInfo = Invoke-RestMethod -Uri "$baseUri/object_info" -Method Get -TimeoutSec 5
        } catch {
            if ((Get-Date) -ge $deadline) { throw "ComfyUI health endpoints did not become ready before timeout" }
        }
    } while ($null -eq $stats -or $null -eq $objectInfo)
    foreach ($node in @("CheckpointLoaderSimple", "EmptyLatentImage", "CLIPTextEncode", "KSampler", "VAEDecode", "SaveImage")) {
        if ($null -eq $objectInfo.$node) { throw "ComfyUI /object_info is missing required node $node" }
    }
    Write-Safe "ComfyUI /system_stats and /object_info verified"

    $graph = New-SdxlGraph $checkpoint.Name
    $body = @{ prompt = $graph; client_id = ("jinx-windows-smoke-" + [Guid]::NewGuid().ToString("N")) } | ConvertTo-Json -Depth 12
    $submitted = Invoke-RestMethod -Uri "$baseUri/prompt" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 30
    if ([string]::IsNullOrWhiteSpace([string]$submitted.prompt_id)) { throw "ComfyUI prompt response has no prompt_id" }
    $promptId = [string]$submitted.prompt_id
    do {
        Start-Sleep -Seconds 2
        if ($process.HasExited) { throw "ComfyUI exited while polling image history" }
        try { $history = Invoke-RestMethod -Uri "$baseUri/history/$promptId" -Method Get -TimeoutSec 10 } catch { $history = $null }
        if ((Get-Date) -ge $deadline) { throw "ComfyUI /history did not complete before timeout" }
    } while ($null -eq $history -or $null -eq $history.$promptId)
    $outputs = $history.$promptId.outputs
    $images = @($outputs.PSObject.Properties | ForEach-Object { @($_.Value.images) } | Where-Object { $null -ne $_ })
    if ($images.Count -lt 1) { throw "ComfyUI history completed without an image output" }
    $image = $images[0]
    $query = "filename=$([Uri]::EscapeDataString([string]$image.filename))&subfolder=$([Uri]::EscapeDataString([string]$image.subfolder))&type=$([Uri]::EscapeDataString([string]$image.type))"
    $imagePath = Join-Path $temporary "result.png"
    $null = Invoke-WebRequest -Uri "$baseUri/view?$query" -Method Get -TimeoutSec 30 -OutFile $imagePath
    $bytes = [IO.File]::ReadAllBytes($imagePath)
    if ($bytes.Length -lt 8 -or ($bytes[0..7] -join ",") -ne "137,80,78,71,13,10,26,10") { throw "ComfyUI /view response is not a PNG" }
    Write-Safe ("Windows NVIDIA ComfyUI image smoke passed: prompt {0}, {1} bytes" -f $promptId, $bytes.Length)
} catch {
    Write-Error (Protect-Text $_.Exception.Message)
    exit 1
} finally {
    if ($null -ne $process) {
        try {
            if (-not $process.HasExited) { $process.Kill($true) }
            $process.WaitForExit(10000)
        } catch { Write-Safe ("ComfyUI cleanup warning: " + $_.Exception.Message) }
    }
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Recurse -Force -ErrorAction SilentlyContinue }
}
