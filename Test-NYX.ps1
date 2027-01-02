# Development only. Never launches the production installer or modifies a profile.
[CmdletBinding()]
param(
    [ValidateSet('Quick','Regression','Windows','Live','Performance','Full')]
    [string]$Mode = 'Regression',
    [string]$InstalledCheckout,
    [string]$Python,
    [string]$Model,
    [string]$Checkpoint,
    [string]$Server,
    [string]$Cases,
    [string]$Baseline,
    [string]$BaselineRef,
    [string]$OutputDirectory,
    [int]$Repeats,
    [int]$Context,
    [int]$MaxTokens,
    [double]$Tolerance,
    [switch]$Prepare,
    [switch]$Staged
)
$ErrorActionPreference = 'Stop'
# Resolve the script path after -File parameter binding, independently of the
# caller's working directory and any separate installation used for testing.
$sourceRoot = [System.IO.Path]::GetDirectoryName($MyInvocation.MyCommand.Path)
if ([string]::IsNullOrWhiteSpace($sourceRoot)) {
    throw 'Run Test-NYX.ps1 from its saved location using -File.'
}
if ([string]::IsNullOrWhiteSpace($InstalledCheckout)) {
    $InstalledCheckout = $sourceRoot
}
$checkout = Get-Item -LiteralPath $InstalledCheckout -Force
if ($checkout -isnot [System.IO.DirectoryInfo]) {
    throw 'InstalledCheckout must point to a directory.'
}
$InstalledCheckout = $checkout.FullName
$oldPath = $env:PATH
try {
    $pins = Get-Content -LiteralPath (Join-Path $sourceRoot 'standalone/windows/tools.json') -Raw | ConvertFrom-Json
    foreach ($key in 'git','node','uv') {
        $pin = $pins.$key
        $dir = Join-Path $InstalledCheckout ('.nyx-tools/' + $key + '-' + $pin.sha256.Substring(0,12))
        $tool = Join-Path $dir $pin.exe
        if ((Test-Path -LiteralPath $tool -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $dir '.nyx-sha256')) -and
            (Get-Content -LiteralPath (Join-Path $dir '.nyx-sha256') -Raw).Trim() -eq $pin.sha256) {
            $env:PATH = (Split-Path -LiteralPath $tool) + [IO.Path]::PathSeparator + $env:PATH
        }
    }
    if (!$Python) {
        $managed = Join-Path $InstalledCheckout '.nyx/venv/Scripts/python.exe'
        if (Test-Path -LiteralPath $managed -PathType Leaf) { $Python = $managed }
        elseif (Get-Command python -CommandType Application -ErrorAction SilentlyContinue) { $Python = 'python' }
        else { $Python = 'python3' }
    }
    $options = @('-B', (Join-Path $sourceRoot 'nyx_qa/run.py'), $Mode, '--installed', $InstalledCheckout)
    foreach ($key in 'Model','Checkpoint','Server','Cases','Baseline','BaselineRef','OutputDirectory','Context','Repeats','MaxTokens','Tolerance') {
        if ($PSBoundParameters.ContainsKey($key)) {
            $value = [Convert]::ToString((Get-Variable -Name $key -ValueOnly), [cultureinfo]::InvariantCulture)
            $options += @(('--' + $key.ToLowerInvariant()), $value)
        }
    }
    if ($Prepare) { $options += '--prepare' }
    if ($Staged) { $options += '--staged' }
    & $Python @options
    $result = $LASTEXITCODE
} finally {
    $env:PATH = $oldPath
}
exit $result
