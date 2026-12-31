# Run in a fresh PowerShell process after the portable uv and Python have been installed.
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot/tools.ps1"
$env:UV_OFFLINE = '1'
$root = Join-Path $NyxTools 'python'
if (!(Test-Path -LiteralPath $root -PathType Container)) { throw 'Prepare NYX Python first.' }
foreach ($mode in @('install', 'sync')) {
    $env:UV_PYTHON_PREFERENCE = 'only-system'
    $env:UV_NO_MANAGED_PYTHON = '1'
    $env:UV_PYTHON = '3.13'
    if ($mode -eq 'install') { Enable-NyxTools } else { Enable-NyxManagedPython }
    $python = Initialize-NyxPython
    if ($python -isnot [string] -or !$python.StartsWith(($root + [IO.Path]::DirectorySeparatorChar), [StringComparison]::OrdinalIgnoreCase)) {
        throw "Expected one private interpreter for $mode, got $python"
    }
    & $python -I -B -c 'import sys; assert sys.version_info[:3] == (3, 12, 16)'
    if ($LASTEXITCODE -ne 0) { throw "Unexpected Python version for $mode" }
}
Write-Host 'NYX | Offline managed Python checks passed.'
