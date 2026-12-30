[CmdletBinding()]
param(
    [string]$Library = 'D:\NYX\library\AI\AI-Thinking',
    [int]$Port = 8899,
    [switch]$Plain
)
$ErrorActionPreference = 'Stop'
$Python = Join-Path $PSScriptRoot '.nyx\venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw 'Build the isolated candidate first. The existing Studio Python will not be used.'
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    throw "Port $Port is occupied. Leave the other server alone."
}
$ModeArgs = if ($Plain) { @('--plain') } else { @('--library', $Library) }
& $Python -I (Join-Path $PSScriptRoot 'standalone\launch.py') --port $Port @ModeArgs
if ($LASTEXITCODE -ne 0) { throw "NYX exited with code $LASTEXITCODE" }
