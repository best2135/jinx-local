[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$TargetPath
)

$ErrorActionPreference = "Stop"

function Protect-Text {
    param([AllowNull()][string]$Text)

    $safe = if ($null -eq $Text) { "" } else { $Text }
    foreach ($name in @(
        "WINDOWS_CODESIGN_CERTIFICATE_BASE64",
        "WINDOWS_CODESIGN_CERTIFICATE_PASSWORD"
    )) {
        $secret = [Environment]::GetEnvironmentVariable($name)
        if (-not [string]::IsNullOrEmpty($secret)) {
            $safe = $safe.Replace($secret, "[redacted]")
        }
    }
    $safe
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

function Get-TargetFile {
    $target = Get-Item -LiteralPath $TargetPath -ErrorAction Stop
    if ($target.PSIsContainer) {
        throw "signing target is a directory: $TargetPath"
    }
    if (($target.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "signing target must not be a reparse-point link: $TargetPath"
    }
    if ($target.Extension -notin @(".exe", ".dll")) {
        throw "signing target must be an .exe or .dll: $TargetPath"
    }
    if ($target.Length -le 0) {
        throw "signing target is empty: $TargetPath"
    }
    $target
}

function Assert-Authenticode {
    param([System.IO.FileInfo]$File)

    $signature = Get-AuthenticodeSignature -FilePath $File.FullName
    if ($signature.Status -ne "Valid") {
        throw "Authenticode verification failed for $($File.Name) (status: $($signature.Status))"
    }
    if ($null -eq $signature.TimeStamperCertificate) {
        throw "Authenticode signature has no trusted timestamp: $($File.Name)"
    }
    $signature
}

try {
    $target = Get-TargetFile
    $certificate = [Environment]::GetEnvironmentVariable("WINDOWS_CODESIGN_CERTIFICATE_BASE64")
    $password = [Environment]::GetEnvironmentVariable("WINDOWS_CODESIGN_CERTIFICATE_PASSWORD")
    if ([string]::IsNullOrEmpty($certificate) -or [string]::IsNullOrEmpty($password)) {
        throw "code signing requires protected WINDOWS_CODESIGN_CERTIFICATE_BASE64 and WINDOWS_CODESIGN_CERTIFICATE_PASSWORD secrets"
    }
    $timestampUrl = [Environment]::GetEnvironmentVariable("JINX_CODESIGN_TIMESTAMP_URL")
    if ([string]::IsNullOrWhiteSpace($timestampUrl)) {
        $timestampUrl = "https://timestamp.digicert.com"
    }

    $signtool = Find-SignTool
    $pfxPath = Join-Path ([IO.Path]::GetTempPath()) ("jinx-sign-{0}.pfx" -f ([Guid]::NewGuid().ToString("N")))
    try {
        try {
            $pfxBytes = [Convert]::FromBase64String($certificate)
            if ($pfxBytes.Length -eq 0) {
                throw "certificate is empty"
            }
            [IO.File]::WriteAllBytes($pfxPath, $pfxBytes)
        } catch {
            throw "code-signing certificate secret is not valid base64"
        }

        $output = & $signtool sign /fd SHA256 /f $pfxPath /p $password /tr $timestampUrl /td SHA256 /d "Jinx" $target.FullName 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) {
            throw (Protect-Text ("signtool failed for {0}: {1}" -f $target.Name, $output.Trim()))
        }
        $null = Assert-Authenticode -File $target

        $verifyOutput = & $signtool verify /pa /all /tw $target.FullName 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) {
            throw (Protect-Text ("signtool verification failed for {0}: {1}" -f $target.Name, $verifyOutput.Trim()))
        }
        Write-Host ("Authenticode signature and timestamp verified: {0}" -f $target.Name)
    } finally {
        Remove-Item -LiteralPath $pfxPath -Force -ErrorAction SilentlyContinue
    }
} catch {
    Write-Error (Protect-Text $_.Exception.Message)
    exit 1
}
