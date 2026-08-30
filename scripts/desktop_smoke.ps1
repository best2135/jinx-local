[CmdletBinding()]
param(
    [ValidateSet("metadata", "package", "handshake", "process", "redaction", "sign", "install", "all")]
    [string]$Mode = "metadata",
    [string]$InstallerPath,
    [string]$ApplicationPath,
    [string]$ExpectedVersion = "0.1.0",
    [string]$PackageRoot,
    [string]$InstallRoot,
    [string]$ExpectedApplicationName = "jinx-desktop.exe",
    [string]$TauriConfigPath,
    [string]$Endpoint,
    [string]$ProcessExecutable,
    [int]$StartupTimeoutSeconds = 20,
    [string]$ExpectedApiVersion,
    [string]$ExpectedRuntimeManifestVersion,
    [switch]$RequireAuthenticodeSignature,
    [switch]$RequireTimestamp,
    [switch]$RequireProcessSmoke
)

$ErrorActionPreference = "Stop"

function Get-SecretValues {
    $names = @(
        "API_SHARED_SECRET",
        "JINX_SMOKE_SECRET",
        "TAURI_SIGNING_PRIVATE_KEY",
        "WINDOWS_CODESIGN_CERTIFICATE_PASSWORD",
        "WINDOWS_CODESIGN_CERTIFICATE_BASE64"
    )
    $values = foreach ($name in $names) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if (-not [string]::IsNullOrEmpty($value)) {
            $value
        }
    }
    @($values | Sort-Object Length -Descending -Unique)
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

function Assert-TauriBundleConfig {
    if ([string]::IsNullOrWhiteSpace($TauriConfigPath)) {
        throw "package metadata check requires -TauriConfigPath"
    }
    $configFile = Get-Item -LiteralPath $TauriConfigPath -ErrorAction Stop
    if ($configFile.PSIsContainer) {
        throw "Tauri config path is a directory: $TauriConfigPath"
    }
    try {
        $config = Get-Content -Raw -LiteralPath $configFile.FullName | ConvertFrom-Json
    } catch {
        throw "Tauri config is not valid JSON: $TauriConfigPath"
    }
    if ($config.productName -ne "Jinx") {
        throw "Tauri productName must remain Jinx"
    }
    if ($config.identifier -ne "app.jinx.local") {
        throw "Tauri identifier must remain app.jinx.local"
    }
    if ($config.version -ne $ExpectedVersion) {
        throw "Tauri config version does not match the expected installer version"
    }
    if ($config.bundle.active -ne $true) {
        throw "Tauri bundling must be active"
    }
    if (@($config.bundle.targets).Count -ne 1 -or @($config.bundle.targets) -notcontains "nsis") {
        throw "Tauri bundle targets must be exactly NSIS"
    }
    foreach ($field in @("resources", "externalBin")) {
        $value = $config.bundle.$field
        if ($null -ne $value -and @($value).Count -gt 0) {
            throw "Tauri bundle.$field must stay empty; managed runtimes are staged after installation"
        }
    }
    if ($config.build.beforeBuildCommand -ne "npm run desktop:web:build" -or $config.build.frontendDist -ne "../desktop/dist") {
        throw "Tauri must build and embed the checked-in desktop frontend"
    }
    if ($config.bundle.windows.nsis.installMode -ne "currentUser") {
        throw "Tauri NSIS installMode must remain currentUser"
    }
    if ($config.bundle.windows.webviewInstallMode.type -ne "downloadBootstrapper" -or $config.bundle.windows.webviewInstallMode.silent -ne $true) {
        throw "Tauri WebView2 strategy must remain the Evergreen download bootstrapper"
    }
    Write-Safe "Tauri bundle metadata verified: current-user NSIS with Evergreen WebView2"
}

function Assert-AuthenticodeSignature {
    param(
        [System.IO.FileInfo]$File,
        [switch]$RequireTimestamp
    )
    $signature = Get-AuthenticodeSignature -FilePath $File.FullName
    if ($signature.Status -ne "Valid") {
        throw "Authenticode signature is not valid for $($File.Name) (status: $($signature.Status))"
    }
    if ($RequireTimestamp -and $null -eq $signature.TimeStamperCertificate) {
        throw "Authenticode signature has no trusted timestamp: $($File.Name)"
    }
    $signature
}

function Assert-InstallerMetadata {
    if ([string]::IsNullOrWhiteSpace($InstallerPath)) {
        throw "installer metadata check requires -InstallerPath"
    }
    $item = Get-Item -LiteralPath $InstallerPath -ErrorAction Stop
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "installer must not be a reparse-point link: $InstallerPath"
    }
    if (-not $item.PSIsContainer -and $item.Extension -ieq ".exe") {
        # expected
    } else {
        throw "installer must be a regular .exe file: $InstallerPath"
    }
    $expectedName = "Jinx_{0}_x64-setup.exe" -f $ExpectedVersion
    if ($item.Name -cne $expectedName -and $item.Name -ine $expectedName) {
        throw "installer filename '$($item.Name)' does not match '$expectedName'"
    }
    if ($item.Length -le 0) {
        throw "installer is empty: $InstallerPath"
    }
    if ($RequireAuthenticodeSignature) {
        $null = Assert-AuthenticodeSignature -File $item -RequireTimestamp:$RequireTimestamp
    }
    if (-not [string]::IsNullOrWhiteSpace($ApplicationPath)) {
        $application = Get-Item -LiteralPath $ApplicationPath -ErrorAction Stop
        if ($application.PSIsContainer -or $application.Extension -ine ".exe") {
            throw "packaged application must be a regular .exe file: $ApplicationPath"
        }
        if ($RequireAuthenticodeSignature) {
            $null = Assert-AuthenticodeSignature -File $application -RequireTimestamp:$RequireTimestamp
        }
    }
    Write-Safe ("installer metadata verified: {0} ({1} bytes)" -f $item.Name, $item.Length)
}

function Get-RelativePackagePath {
    param(
        [System.IO.FileInfo]$File,
        [System.IO.DirectoryInfo]$Root
    )
    $relative = $File.FullName.Substring($Root.FullName.Length) -replace "^[\\/]+", ""
    "/" + $relative.Replace("\", "/").ToLowerInvariant() + "/"
}

function Assert-NoForbiddenPayload {
    if ([string]::IsNullOrWhiteSpace($PackageRoot)) {
        throw "package payload check requires -PackageRoot; pass an extracted install/bundle directory"
    }
    $root = Get-Item -LiteralPath $PackageRoot -ErrorAction Stop
    if (-not $root.PSIsContainer) {
        throw "package root is not a directory: $PackageRoot"
    }
    if (($root.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "package root must not be a reparse-point link: $PackageRoot"
    }
    $forbiddenExtensions = @(".ckpt", ".gguf", ".pth", ".safetensors")
    $forbiddenNames = @("comfyui.exe", "nvcuda.dll", "nvml.dll", "nvapi.dll", "nvapi64.dll", "nvlddmkm.sys", "nvdisplay.container.exe", "nvcontainer.exe", "nvcc.exe", "ollama.exe", "python.exe", "pythonw.exe")
    $forbiddenTokens = @(
        "/runtime/",
        "/runtimes/",
        "/backend/",
        "/comfyui/",
        "/ollama/",
        "/models/",
        "/checkpoints/",
        "/diffusion_models/",
        "/text_encoders/",
        "/loras/",
        "/controlnet/",
        "/driver/",
        "/drivers/",
        "/cuda-toolkit/",
        "/cudatoolkit/",
        "/full-cuda/",
        "/cuda/bin/",
        "/cuda/include/",
        "/cuda/lib64/",
        "/nsight/"
    )
    $weightName = [regex]::new("(?:^|[-_.])(model|weights|pytorch_model|diffusion_model)(?:[-_.]|$)", [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    $matches = @()
    foreach ($file in @(Get-ChildItem -LiteralPath $root.FullName -Recurse -File -Force)) {
        if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "package root contains a reparse-point link: $($file.FullName)"
        }
        $relative = Get-RelativePackagePath -File $file -Root $root
        $name = $file.Name.ToLowerInvariant()
        $isForbidden = $forbiddenExtensions -contains $file.Extension.ToLowerInvariant()
        $isForbidden = $isForbidden -or ($forbiddenNames -contains $name)
        $isForbidden = $isForbidden -or ($name -match "nvidia-driver|cuda-toolkit|cudatoolkit|full-cuda|nvcc")
        foreach ($token in $forbiddenTokens) {
            if ($relative.Contains($token)) {
                $isForbidden = $true
            }
        }
        if ($file.Extension -ieq ".bin" -and $weightName.IsMatch($file.BaseName)) {
            $isForbidden = $true
        }
        if ($isForbidden) {
            $matches += $relative.Trim("/")
        }
    }
    if ($matches.Count -gt 0) {
        throw "forbidden model/driver/toolkit payload(s): $($matches -join ', ')"
    }
    Write-Safe "package payload policy verified: no model weights, NVIDIA driver, or full CUDA toolkit"
}

function Assert-Handshake {
    if ([string]::IsNullOrWhiteSpace($Endpoint)) {
        throw "handshake check requires -Endpoint"
    }
    $uri = [Uri]$Endpoint
    if ($uri.Scheme -ne "http" -or $uri.Host -notin @("127.0.0.1", "localhost")) {
        throw "handshake endpoint must be an authenticated loopback HTTP URL"
    }
    $secret = [Environment]::GetEnvironmentVariable("JINX_SMOKE_SECRET")
    if ([string]::IsNullOrEmpty($secret)) {
        $secret = [Environment]::GetEnvironmentVariable("API_SHARED_SECRET")
    }
    if ([string]::IsNullOrEmpty($secret)) {
        throw "handshake check requires JINX_SMOKE_SECRET or API_SHARED_SECRET in the environment"
    }
    try {
        $response = Invoke-RestMethod -Uri $Endpoint -Method Get -Headers @{ "X-Internal-Secret" = $secret } -TimeoutSec 10
    } catch {
        throw (Protect-Text ("authenticated handshake request failed: " + $_.Exception.Message))
    }
    if ($null -eq $response -or $response.contract_version -ne 1) {
        throw "handshake response does not use contract version 1"
    }
    if ([string]::IsNullOrWhiteSpace([string]$response.api_version)) {
        throw "handshake response is missing api_version"
    }
    if ([string]::IsNullOrWhiteSpace([string]$response.runtime_manifest_version)) {
        throw "handshake response is missing runtime_manifest_version"
    }
    if (-not [string]::IsNullOrWhiteSpace($ExpectedApiVersion) -and [string]$response.api_version -ne $ExpectedApiVersion) {
        throw "handshake API version does not match the expected version"
    }
    if (-not [string]::IsNullOrWhiteSpace($ExpectedRuntimeManifestVersion) -and [string]$response.runtime_manifest_version -ne $ExpectedRuntimeManifestVersion) {
        throw "handshake runtime-manifest version does not match the expected version"
    }
    Write-Safe ("authenticated handshake verified: API {0}, runtime manifest {1}" -f $response.api_version, $response.runtime_manifest_version)
}

function Get-MatchingProcesses {
    param([string]$Executable)
    $fullPath = [IO.Path]::GetFullPath($Executable)
    $name = [IO.Path]::GetFileNameWithoutExtension($fullPath)
    $matches = @()
    foreach ($process in @(Get-Process -Name $name -ErrorAction SilentlyContinue)) {
        try {
            if ([string]::Equals($process.Path, $fullPath, [StringComparison]::OrdinalIgnoreCase)) {
                $matches += $process
            }
        } catch {
            throw "could not obtain process path for lifecycle evidence; run on a Windows runner with process inspection permissions"
        }
    }
    $matches
}

function Assert-ProcessLifecycle {
    if ([string]::IsNullOrWhiteSpace($ProcessExecutable)) {
        if ($RequireProcessSmoke) {
            throw "process lifecycle evidence is required but -ProcessExecutable was not supplied"
        }
        Write-Safe "process lifecycle evidence unavailable: no executable supplied"
        return
    }
    $executable = Get-Item -LiteralPath $ProcessExecutable -ErrorAction Stop
    if ($executable.PSIsContainer) {
        throw "process executable is a directory: $ProcessExecutable"
    }
    $preexisting = @(Get-MatchingProcesses -Executable $executable.FullName)
    if ($preexisting.Count -gt 0) {
        throw "process lifecycle evidence is not isolated: the executable is already running"
    }
    $started = @()
    try {
        $first = Start-Process -FilePath $executable.FullName -PassThru -WindowStyle Hidden
        $started += $first
        $deadline = (Get-Date).AddSeconds($StartupTimeoutSeconds)
        do {
            Start-Sleep -Milliseconds 250
            $matches = @(Get-MatchingProcesses -Executable $executable.FullName)
            if ($matches.Count -gt 0) {
                break
            }
        } while ((Get-Date) -lt $deadline)
        if ($matches.Count -eq 0) {
            throw "process did not remain running; startup/single-instance evidence unavailable"
        }
        $second = Start-Process -FilePath $executable.FullName -PassThru -WindowStyle Hidden
        $started += $second
        Start-Sleep -Seconds 2
        $matches = @(Get-MatchingProcesses -Executable $executable.FullName)
        if ($matches.Count -gt 1) {
            throw "single-instance check failed: more than one process is running"
        }
        Write-Safe "single-instance process check passed"
    } finally {
        foreach ($process in $started) {
            try {
                if (-not $process.HasExited) {
                    Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
                }
            } catch {
                # Cleanup is best effort; the explicit post-check below catches
                # a process that remains alive.
            }
        }
        Start-Sleep -Seconds 1
        $remaining = @(Get-MatchingProcesses -Executable $executable.FullName)
        if ($remaining.Count -gt 0) {
            foreach ($process in $remaining) {
                Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            }
            throw "process cleanup check failed: the application process remained after shutdown"
        }
        Write-Safe "process cleanup check passed"
    }
}

function Assert-SecretRedaction {
    $probe = [Environment]::GetEnvironmentVariable("JINX_SMOKE_SECRET")
    if ([string]::IsNullOrEmpty($probe)) {
        throw "secret redaction check requires a temporary JINX_SMOKE_SECRET probe"
    }
    $rendered = Protect-Text ("diagnostic probe: " + $probe)
    if ($rendered.Contains($probe)) {
        throw "secret redaction failed"
    }
    if (-not $rendered.Contains("[redacted]")) {
        throw "secret redaction did not replace the probe"
    }
    Write-Safe "secret redaction check passed"
}

function Assert-InstalledApplication {
    if ([string]::IsNullOrWhiteSpace($InstallerPath)) {
        throw "install check requires -InstallerPath"
    }
    if ([string]::IsNullOrWhiteSpace($InstallRoot)) {
        throw "install check requires -InstallRoot"
    }
    if ([string]::IsNullOrWhiteSpace($ExpectedApplicationName) -or $ExpectedApplicationName -notmatch "^[A-Za-z0-9_.-]+\.exe$") {
        throw "install check requires a simple executable name in -ExpectedApplicationName"
    }
    $installer = Get-Item -LiteralPath $InstallerPath -ErrorAction Stop
    if ($installer.PSIsContainer -or $installer.Extension -ine ".exe") {
        throw "installer must be a regular .exe file: $InstallerPath"
    }
    if (($installer.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "installer must not be a reparse-point link: $InstallerPath"
    }
    $rootPath = [IO.Path]::GetFullPath($InstallRoot)
    if ([IO.Path]::GetPathRoot($rootPath) -eq $rootPath) {
        throw "install check refuses a filesystem root: $InstallRoot"
    }
    if (Test-Path -LiteralPath $rootPath) {
        throw "install check requires a new empty install root: $InstallRoot"
    }
    $createdRoot = $false
    try {
        $arguments = @("/S", "/D=$rootPath")
        $process = Start-Process -FilePath $installer.FullName -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden
        if ($process.ExitCode -ne 0) {
            throw "silent installer exited with code $($process.ExitCode)"
        }
        $createdRoot = Test-Path -LiteralPath $rootPath -PathType Container
        if (-not $createdRoot) {
            throw "silent installer did not create the requested install root"
        }
        $installedApplication = Get-Item -LiteralPath (Join-Path $rootPath $ExpectedApplicationName) -ErrorAction Stop
        if ($installedApplication.PSIsContainer -or $installedApplication.Extension -ine ".exe") {
            throw "installed application is not a regular executable: $($installedApplication.FullName)"
        }
        if (($installedApplication.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
            throw "installed application must not be a reparse-point link: $($installedApplication.FullName)"
        }
        $null = Assert-AuthenticodeSignature -File $installedApplication -RequireTimestamp:$RequireTimestamp
        Write-Safe ("clean install verified: {0} ({1})" -f $installedApplication.Name, $installedApplication.FullName)
    } finally {
        if ($createdRoot) {
            $uninstaller = Join-Path $rootPath "uninstall.exe"
            if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
                try {
                    $uninstall = Start-Process -FilePath $uninstaller -ArgumentList @("/S") -Wait -PassThru -WindowStyle Hidden
                    if ($uninstall.ExitCode -ne 0) {
                        throw "silent uninstall exited with code $($uninstall.ExitCode)"
                    }
                } catch {
                    Write-Safe ("clean install teardown warning: {0}" -f $_.Exception.Message)
                }
            }
            Remove-Item -LiteralPath $rootPath -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Find-SignTool {
    $command = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
    if ($null -ne $command) {
        return $command.Source
    }

    $kitRoots = @()
    try {
        $registry = Get-ItemProperty `
            -Path "HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots" `
            -Name "KitsRoot10" `
            -ErrorAction Stop
        if (-not [string]::IsNullOrWhiteSpace([string]$registry.KitsRoot10)) {
            $kitRoots += [string]$registry.KitsRoot10
        }
    } catch {
        # Fall back to the standard Windows SDK installation location.
    }
    $programFilesX86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    if (-not [string]::IsNullOrWhiteSpace($programFilesX86)) {
        $kitRoots += (Join-Path $programFilesX86 "Windows Kits\10")
    }
    foreach ($kitRoot in @($kitRoots | Sort-Object -Unique)) {
        $binRoot = Join-Path $kitRoot "bin"
        if (-not (Test-Path -LiteralPath $binRoot -PathType Container)) {
            continue
        }
        $versionedBins = @(Get-ChildItem -LiteralPath $binRoot -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)
        foreach ($versionedBin in $versionedBins) {
            $candidate = Join-Path $versionedBin.FullName "x64\signtool.exe"
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                return $candidate
            }
        }
        $candidate = Join-Path $binRoot "x64\signtool.exe"
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return $candidate
        }
    }
    throw "signtool.exe is unavailable; a Windows SDK signing tool is required for release evidence"
}

function Sign-Executables {
    $certificate = [Environment]::GetEnvironmentVariable("WINDOWS_CODESIGN_CERTIFICATE_BASE64")
    $password = [Environment]::GetEnvironmentVariable("WINDOWS_CODESIGN_CERTIFICATE_PASSWORD")
    if ([string]::IsNullOrEmpty($certificate) -or [string]::IsNullOrEmpty($password)) {
        throw "code signing requires protected WINDOWS_CODESIGN_CERTIFICATE_BASE64 and WINDOWS_CODESIGN_CERTIFICATE_PASSWORD secrets"
    }
    $paths = @()
    if (-not [string]::IsNullOrWhiteSpace($InstallerPath)) {
        $paths += (Get-Item -LiteralPath $InstallerPath -ErrorAction Stop).FullName
    }
    if (-not [string]::IsNullOrWhiteSpace($ApplicationPath)) {
        $application = Get-Item -LiteralPath $ApplicationPath -ErrorAction Stop
        if ($application.PSIsContainer -or $application.Extension -ine ".exe") {
            throw "packaged application must be a regular .exe file: $ApplicationPath"
        }
        $paths += $application.FullName
    }
    if (-not [string]::IsNullOrWhiteSpace($PackageRoot)) {
        # Only sign the files directly in the supplied bundle root.  The Rust
        # target tree contains build-script executables that are not shipped.
        $paths += @(Get-ChildItem -LiteralPath $PackageRoot -File -Filter "*.exe" -Force | ForEach-Object { $_.FullName })
    }
    $paths = @($paths | Sort-Object -Unique)
    if ($paths.Count -eq 0) {
        throw "code signing requires -InstallerPath or -PackageRoot containing executable files"
    }
    $signtool = Find-SignTool
    $pfxPath = Join-Path ([IO.Path]::GetTempPath()) ("jinx-sign-{0}.pfx" -f ([Guid]::NewGuid().ToString("N")))
    try {
        try {
            [IO.File]::WriteAllBytes($pfxPath, [Convert]::FromBase64String($certificate))
        } catch {
            throw "code-signing certificate secret is not valid base64"
        }
        $timestampUrl = [Environment]::GetEnvironmentVariable("JINX_CODESIGN_TIMESTAMP_URL")
        if ([string]::IsNullOrWhiteSpace($timestampUrl)) {
            $timestampUrl = "https://timestamp.digicert.com"
        }
        foreach ($path in $paths) {
            $output = & $signtool sign /fd SHA256 /f $pfxPath /p $password /tr $timestampUrl /td SHA256 /d "Jinx" $path 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) {
                throw (Protect-Text ("signtool failed for {0}: {1}" -f [IO.Path]::GetFileName($path), $output.Trim()))
            }
            $signedFile = Get-Item -LiteralPath $path -ErrorAction Stop
            $null = Assert-AuthenticodeSignature -File $signedFile -RequireTimestamp:$RequireTimestamp
        }
        $timestampNote = if ($RequireTimestamp) { " and trusted timestamps" } else { "" }
        Write-Safe ("Authenticode signatures verified for {0} executable(s){1}" -f $paths.Count, $timestampNote)
    } finally {
        Remove-Item -LiteralPath $pfxPath -Force -ErrorAction SilentlyContinue
    }
}

try {
    switch ($Mode) {
        "metadata" { Assert-InstallerMetadata }
        "package" {
            Assert-TauriBundleConfig
            Assert-InstallerMetadata
            Assert-NoForbiddenPayload
        }
        "handshake" { Assert-Handshake }
        "process" { Assert-ProcessLifecycle }
        "redaction" { Assert-SecretRedaction }
        "sign" { Sign-Executables }
        "install" { Assert-InstalledApplication }
        "all" {
            Assert-TauriBundleConfig
            Assert-InstallerMetadata
            Assert-NoForbiddenPayload
            Assert-Handshake
            Assert-ProcessLifecycle
            Assert-SecretRedaction
        }
    }
} catch {
    $message = Protect-Text $_.Exception.Message
    Write-Error $message
    exit 1
}
