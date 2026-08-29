[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Lock,

    [Parameter(Mandatory = $true)]
    [string]$CPythonArchive,

    [Parameter(Mandatory = $true)]
    [string]$Wheelhouse,

    [Parameter(Mandatory = $true)]
    [string]$Output,

    [string]$ApiRoot = "api",
    [string]$ScriptsRoot = "scripts",
    [string]$MetadataDir,
    [string]$PythonExe = "python",
    [switch]$Development,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

# This wrapper never invokes pip or resolves dependencies. The Python
# executable is only the publisher-side interpreter used to run the
# dependency-free validator/builder; the bundle itself contains the pinned
# CPython embeddable distribution named by the lock file.
$builder = Join-Path $PSScriptRoot "backend_bundle.py"
$arguments = @(
    $builder,
    "build",
    $Lock,
    "--cpython-archive", $CPythonArchive,
    "--wheelhouse", $Wheelhouse,
    "--api-root", $ApiRoot,
    "--scripts-root", $ScriptsRoot,
    "--output", $Output
)
if ($MetadataDir) {
    $arguments += @("--metadata-dir", $MetadataDir)
}
if ($Development) {
    $arguments += "--development"
}
if ($Force) {
    $arguments += "--force"
}

& $PythonExe @arguments
if ($LASTEXITCODE -ne 0) {
    throw "backend bundle build failed with exit code $LASTEXITCODE"
}
